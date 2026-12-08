import importlib.util,json,pathlib,subprocess,sys,tempfile,unittest
root=pathlib.Path(__file__).resolve().parents[1]
def load(name,path):
    s=importlib.util.spec_from_file_location(name,root/path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
core=load('presence_core','custom_components/router_push_presence/core.py')
redact=load('presence_redact','custom_components/router_push_presence/redact.py')
sys.path.insert(0,str(root/'routeros'));import generate_routeros
MAC='AA:BB:CC:DD:EE:FF'

def snapshot(hosts,stations=(),**top):
    return dict({'version':1,'interval':10,'complete':True,'interfaces':[{'id':'ap1','name':'wifi1','ssid':'Дом'}],
                 'stations':[{'mac':m,'interface':'ap1'} for m in stations],'hosts':hosts},**top)

class TestPrivateMac(unittest.TestCase):
    def test_locally_administered_bit(self):
        for mac in ('02:00:00:00:00:01','AA:BB:CC:DD:EE:FF','DA:A1:19:00:00:01','F6:00:00:00:00:00','AE:00:00:00:00:00'):
            self.assertTrue(core.is_private_mac(mac),mac)
        for mac in ('A8:BB:CC:DD:EE:FF','00:11:22:33:44:55','F4:00:00:00:00:00','01:00:5E:00:00:01'):
            self.assertFalse(core.is_private_mac(mac),mac)

class TestPayloadDecoding(unittest.TestCase):
    def test_utf8_bytes_accepted(self):
        e=core.Engine();data=snapshot([{'mac':MAC,'ip':'10.0.0.2','hostname':'phone','label':'Телефон Ани'}])
        self.assertIsNone(e.snapshot('a',json.dumps(data,ensure_ascii=False).encode(),0))
        self.assertEqual(e.inventory[MAC]['label'],'Телефон Ани')
    def test_invalid_utf8_replaced_without_dropping_snapshot(self):
        e=core.Engine();data=snapshot([{'mac':MAC,'ip':'10.0.0.2','hostname':'phone','label':'@@C@@'}],[MAC])
        for prefix in (b'',b'\xef\xbb\xbf'):
            raw=prefix+json.dumps(data,ensure_ascii=False).encode().replace(b'@@C@@','Па'.encode('cp1251'))
            self.assertIsNone(e.snapshot('a',raw,0),prefix)
            self.assertEqual(e.inventory[MAC]['label'],'\ufffd\ufffd')
        self.assertEqual(e.ssid_choices(['a']),['Дом'])
        self.assertEqual(e.evaluate({MAC:{'sources':['a'],'ssids':['Дом']}},0)[MAC],'home')
    def test_encoded_surrogates_become_replacement_characters(self):
        # json.loads(bytes) would let ED A0 80 through as a lone surrogate.
        self.assertEqual(core.parse_payload(b'{"c":"\xed\xa0\x80"}'),{'c':'\ufffd\ufffd\ufffd'})
    def test_mac_must_be_ascii_and_version_an_integer(self):
        bad='aa:bb:cc:dd:ee:\ufb00'
        self.assertEqual(core.Engine().snapshot('a',json.dumps(snapshot([],[bad])).encode(),0),'a station has an invalid mac')
        e=core.Engine();self.assertIsNone(e.snapshot('a',json.dumps(snapshot([{'mac':bad}])).encode(),0))
        self.assertEqual(e.inventory,{})  # a host record with a bad MAC is dropped, not the snapshot
        for version in (True,1.0,'1',None):
            self.assertEqual(core.Engine().snapshot('a',json.dumps(snapshot([],version=version)).encode(),0),'version is not 1',version)
    def test_inventory_retention(self):
        e=core.Engine();other='02:00:00:00:00:09'
        e.snapshot('a',json.dumps(snapshot([{'mac':MAC},{'mac':other}])).encode(),0,wall=100)
        self.assertEqual(e.seen,{MAC:100,other:100})
        self.assertEqual(e.prune_inventory({MAC},cutoff=100),[])
        self.assertEqual(e.prune_inventory({MAC},cutoff=101),[other])
        self.assertEqual(set(e.inventory),{MAC});self.assertEqual(set(e.seen),{MAC})
    def test_dirty_only_on_persistent_changes(self):
        e=core.Engine();raw=json.dumps(snapshot([{'mac':MAC,'ip':'10.0.0.2'}],[MAC])).encode()
        self.assertIsNone(e.snapshot('a',raw,0,wall=0));self.assertTrue(e.dirty)
        e.dirty=False
        self.assertIsNone(e.snapshot('a',raw,10,wall=10));self.assertFalse(e.dirty)  # Same data, same hour.
        self.assertIsNone(e.snapshot('a',raw,20,wall=core.SEEN_RESOLUTION));self.assertTrue(e.dirty)
        e.dirty=False
        self.assertIsNone(e.snapshot('a',raw.replace(b'10.0.0.2',b'10.0.0.3'),30,wall=core.SEEN_RESOLUTION));self.assertTrue(e.dirty)
        e.dirty=False
        data=snapshot([],[MAC]);data['interfaces'][0]['ssid']='Новая'
        self.assertIsNone(e.snapshot('a',json.dumps(data).encode(),40));self.assertTrue(e.dirty)
    def test_separate_dhcp_router_and_ap_settle(self):
        e=core.Engine()
        lease=json.dumps({'version':1,'interval':10,'hosts':[{'mac':MAC,'ip':'10.0.0.2','label':'Аня'}]}).encode()
        reg=json.dumps(snapshot([],[MAC])).encode()
        for now in (0,10):
            self.assertIsNone(e.snapshot('main',lease,now));self.assertIsNone(e.snapshot('cap',reg,now))
        e.dirty=False
        e.snapshot('main',lease,20);e.snapshot('cap',reg,20)
        self.assertFalse(e.dirty)
        row=e.inventory[MAC]
        self.assertEqual((row['source'],row['ssid'],row['ip'],row['label']),('cap','Дом','10.0.0.2','Аня'))
        self.assertEqual(e.observations['main']['interfaces'],{});self.assertTrue(e.observations['main']['complete'])
    def test_retention_clamps_future_timestamps(self):
        e=core.Engine();e.snapshot('a',json.dumps(snapshot([{'mac':MAC}])).encode(),0,wall=10**12)
        self.assertEqual(e.prune_inventory(set(),cutoff=50,now=100),[]);self.assertEqual(e.seen[MAC],100)
        self.assertEqual(e.prune_inventory(set(),cutoff=101,now=200),[MAC])
    def test_invalid_json_bytes_still_rejected(self):
        self.assertEqual(core.Engine().snapshot('a',b'\xff\xfe{',0),'not valid JSON')
    def test_str_payload_unchanged(self):
        self.assertEqual(core.parse_payload('{"a":"\\udc80"}'),{'a':'\udc80'})
    def test_bom_and_utf16_payloads_accepted(self):
        data=snapshot([{'mac':MAC,'ip':'10.0.0.2','hostname':'phone'}],[MAC])
        for raw in (b'\xef\xbb\xbf'+json.dumps(data).encode(),json.dumps(data).encode('utf-16')):
            self.assertIsNone(core.Engine().snapshot('a',raw,0))
    def test_deep_nesting_rejected_without_raising(self):
        self.assertIn(core.Engine().snapshot('a',b'['*100000+b']'*100000,0),('JSON nested too deeply','not a JSON object'))
    def test_huge_integer_in_unknown_field_ignored(self):
        raw=json.dumps(snapshot([],[MAC])).encode()
        self.assertIsNone(core.Engine().snapshot('a',raw[:-1]+b', "x": -'+b'9'*5000+b'}',0))
        big=raw.replace(b'"interval": 10',b'"interval": '+b'9'*5000)
        self.assertNotEqual(big,raw);self.assertEqual(core.Engine().snapshot('a',big,0),'interval is not an integer from 1 to 300')
    def test_equal_host_values_from_two_sources_last_sender_owns_without_disk_writes(self):
        e=core.Engine();e.sources={'r','s'}
        lease=lambda: json.dumps({'version':1,'interval':10,'hosts':[{'mac':MAC,'ip':'1.2.3.4','hostname':'p'}]}).encode()
        e.snapshot('r',lease(),0);e.snapshot('s',lease(),0)
        self.assertEqual(e.inventory[MAC]['ip_source'],'s')
        for now in range(10,60,10):
            e.dirty=False;e.snapshot('r',lease(),now);e.snapshot('s',lease(),now);self.assertFalse(e.dirty)
        e.snapshot('s',lease().replace(b'1.2.3.4',b'1.2.3.5'),60)
        self.assertEqual((e.inventory[MAC]['ip'],e.inventory[MAC]['ip_source']),('1.2.3.5','s'))
        e.inventory[MAC]['hostname_source']='gone'  # an owner that is no longer configured is taken over and saved
        e.dirty=False;e.snapshot('r',lease().replace(b'1.2.3.4',b'1.2.3.5'),70)
        self.assertEqual(e.inventory[MAC]['hostname_source'],'r');self.assertTrue(e.dirty)
    def test_non_string_host_fields_dropped(self):
        e=core.Engine();e.snapshot('a',json.dumps(snapshot([{'mac':MAC,'ip':5,'hostname':['x'],'label':{'a':1}}])).encode(),0)
        self.assertEqual(e.inventory[MAC],{'mac':MAC,'source':'a'})
    def test_rows_keep_only_documented_scalar_fields(self):
        e=core.Engine();data=snapshot([{'mac':MAC,'ip':'10.0.0.2','hostname':'n\ud800','x':[[[1]]],'ssid':['S']}],[MAC])
        data['interfaces'][0].update(vlan='10',extra={'a':[1]},bridge=5)
        data['stations'][0]['deep']=[[[]]]
        self.assertIsNone(e.snapshot('a',json.dumps(data).encode(),0))
        self.assertEqual(set(e.inventory[MAC]),{'mac','source','ip','hostname','ip_source','hostname_source','ssid','interface','vlan'})
        self.assertEqual(e.inventory[MAC]['hostname'],'n\ufffd');self.assertEqual(e.inventory[MAC]['ssid'],'Дом')
        self.assertEqual(e.catalog['a']['ap1'],{'id':'ap1','name':'wifi1','ssid':'Дом','vlan':'10','enabled':True,'running':True})
        self.assertEqual(e.observations['a']['stations'],[{'mac':MAC,'interface':'ap1'}])
    def test_surrogate_interface_id_is_storable(self):
        e=core.Engine();data=snapshot([],[MAC]);data['interfaces'][0]['id']='\ud800';data['stations'][0]['interface']='\ud800'
        self.assertIsNone(e.snapshot('a',json.dumps(data).encode(),0))
        self.assertEqual(list(e.catalog['a']),['\ufffd']);self.assertEqual(e.observations['a']['stations'][0]['interface'],'\ufffd')
    def test_oversized_bytes_rejected(self):
        self.assertEqual(core.Engine().snapshot('a',b' '*1048577,0),'snapshot over 1 MiB')

class TestValidation(unittest.TestCase):
    """Protocol section 2.6: what decides presence is strict, what is only shown is lenient."""
    def reason(self,data):
        e=core.Engine();result=e.snapshot('a',data if isinstance(data,str) else json.dumps(data),0)
        if result is not None:
            self.assertEqual((e.observations,e.catalog,e.inventory),({},{},{}))  # a rejection changes nothing
        return result
    def test_rejections_name_the_broken_rule(self):
        iface={'id':'ap1','ssid':'Home'}
        cases=[
            ('"x"','not a JSON object'),('{"version":1,"interval":10,',"not valid JSON"),
            ('{"version":1,"interval":10,"x":NaN}','not valid JSON'),('{"version":1,"interval":10,"x":-Infinity}','not valid JSON'),
            ('{"version":1,"interval":10,"hosts":[{"mac":"AA:BB:CC:DD:EE:FF","label":Infinity}]}','not valid JSON'),
            ({'interval':10},'version is not 1'),({'version':1},'interval is not an integer from 1 to 300'),
            ({'version':1,'interval':0},'interval is not an integer from 1 to 300'),
            ({'version':1,'interval':301},'interval is not an integer from 1 to 300'),
            ({'version':1,'interval':10.0},'interval is not an integer from 1 to 300'),
            ({'version':1,'interval':True},'interval is not an integer from 1 to 300'),
            ('{"version":1,"interval":1e1}','interval is not an integer from 1 to 300'),
            ({'version':1,'interval':10,'complete':None},'complete is not a boolean'),
            ({'version':1,'interval':10,'complete':'true'},'complete is not a boolean'),
            ({'version':1,'interval':10,'interfaces':[]},'complete is required with interfaces'),
            ({'version':1,'interval':10,'complete':True,'interfaces':None},'interfaces is not an array'),
            ({'version':1,'interval':10,'stations':{}},'stations is not an array'),
            ({'version':1,'interval':10,'complete':True,'interfaces':['ap1']},'an element of interfaces is not an object'),
            ({'version':1,'interval':10,'complete':True,'interfaces':[{'ssid':'Home'}]},'an interface has no id'),
            ({'version':1,'interval':10,'complete':True,'interfaces':[{'id':'ap1','ssid':''}]},'an interface has no ssid'),
            ({'version':1,'interval':10,'complete':True,'interfaces':[iface,iface]},'an interface id is repeated'),
            ({'version':1,'interval':10,'complete':True,'interfaces':[dict(iface,enabled=None)]},'an interface has enabled that is not a boolean'),
            ({'version':1,'interval':10,'complete':True,'interfaces':[dict(iface,running=1)]},'an interface has running that is not a boolean'),
            ({'version':1,'interval':10,'complete':True,'interfaces':[iface],'stations':[{'mac':'aa-bb-cc-dd-ee-ff','interface':'ap1'}]},'a station has an invalid mac'),
            ({'version':1,'interval':10,'complete':True,'interfaces':[iface],'stations':[{'mac':MAC,'interface':'ap2'}]},'a station names an interface not in this snapshot'),
            ({'version':1,'interval':10,'stations':[{'mac':MAC,'interface':'ap1'}]},'a station names an interface not in this snapshot'),
            ({'version':1,'interval':10,'complete':True,'interfaces':[iface],'stations':[None]},'an element of stations is not an object'),
        ]
        for data,reason in cases:
            self.assertEqual(self.reason(data),reason,data)
    def test_minimal_snapshots_accepted_with_defaults(self):
        e=core.Engine()
        self.assertIsNone(e.snapshot('a','{"version":1,"interval":60,"complete":true,"interfaces":[{"id":"wlan0","ssid":"Home"}],"stations":[]}',0))
        self.assertEqual(e.observations['a']['interfaces'],{'wlan0':{'id':'wlan0','ssid':'Home','enabled':True,'running':True}})
        self.assertEqual(e.observations['a']['interval'],60)
        for data in ('{"version":1,"interval":60}','{"version":1,"interval":60,"hosts":null,"publisher":5}'):
            self.assertIsNone(e.snapshot('b',data,0))
            self.assertEqual({k:e.observations['b'][k] for k in ('complete','interfaces','stations','publisher')},
                             {'complete':True,'interfaces':{},'stations':[],'publisher':None})
        self.assertIsNone(e.snapshot('c','{"version":2,"version":1,"interval":10,"publisher":"x 1.0"}',0))  # the last key wins
        self.assertEqual(e.observations['c']['publisher'],'x 1.0')
    def test_display_fields_are_lenient(self):
        e=core.Engine()
        data={'version':1,'interval':10,'complete':True,
              'interfaces':[{'id':'a','ssid':'S','name':'','bridge':None,'vlan':20},{'id':'b','ssid':'S','name':7,'bridge':'br','vlan':''},
                            {'id':'c','ssid':'S','vlan':True}],
              'hosts':[{'mac':MAC,'ip':'','hostname':'  ','label':None},'junk',{'mac':'x'},{'ip':'10.0.0.9'},
                       {'mac':'02:00:00:00:00:01','ip':'10.0.0.1','hostname':' h ','label':'L'},
                       {'mac':'02:00:00:00:00:01','ip':'10.0.0.2'}]}
        self.assertIsNone(e.snapshot('a',json.dumps(data),0))
        aps=e.observations['a']['interfaces']
        self.assertEqual(aps['a'],{'id':'a','ssid':'S','vlan':'20','enabled':True,'running':True})
        self.assertEqual(aps['b'],{'id':'b','ssid':'S','bridge':'br','enabled':True,'running':True})
        self.assertNotIn('vlan',aps['c'])
        self.assertEqual(e.inventory[MAC],{'mac':MAC,'source':'a'})
        other=e.inventory['02:00:00:00:00:01']  # repeated MAC: only the last record is used
        self.assertEqual((other['ip'],other.get('hostname'),other.get('label')),('10.0.0.2',None,None))
        for hosts in ({'mac':MAC},'x',None):
            self.assertIsNone(e.snapshot('a',json.dumps(dict(data,hosts=hosts)),0))

class TestHosts(unittest.TestCase):
    """Protocol 3.4: one source per host field; a field left out clears only that source's value."""
    def send(self,e,source,hosts=None,stations=(),interfaces=None,now=0):
        data={'version':1,'interval':10}
        if hosts is not None:data['hosts']=hosts
        if interfaces is not None:data.update(complete=True,interfaces=interfaces,stations=[{'mac':MAC,'interface':i} for i in stations])
        self.assertIsNone(e.snapshot(source,json.dumps(data),now))
        return e.inventory.get(MAC,{})
    def test_field_left_out_clears_only_the_same_source(self):
        e=core.Engine();e.sources={'dhcp','ctl'}
        self.send(e,'dhcp',[{'mac':MAC,'ip':'10.0.0.2','hostname':'phone'}])
        row=self.send(e,'ctl',[{'mac':MAC,'label':'Аня'}])
        self.assertEqual((row['ip'],row['hostname'],row['label']),('10.0.0.2','phone','Аня'))
        row=self.send(e,'dhcp',[{'mac':MAC,'ip':'10.0.0.3'}])
        self.assertEqual((row['ip'],row.get('hostname'),row['label']),('10.0.0.3',None,'Аня'))
        row=self.send(e,'ctl',[{'mac':MAC,'ip':'10.0.0.4'}])  # a present field replaces whichever source sent it
        self.assertEqual((row['ip'],row['ip_source'],row.get('label')),('10.0.0.4','ctl',None))
        row=self.send(e,'dhcp',[{'mac':MAC}])
        self.assertEqual(row['ip'],'10.0.0.4')
        row=self.send(e,'dhcp',None);row=self.send(e,'dhcp',[])  # no record: untouched
        self.assertEqual(row['ip'],'10.0.0.4')
    def test_name_sent_last_by_a_source_clears_when_it_drops_it(self):
        # Router and controller both send the label; the controller last. The router then stops
        # listing the MAC and the controller drops the alias: the label must go.
        e=core.Engine();e.sources={'router','ctrl'}
        self.send(e,'router',[{'mac':MAC,'label':'Kid tablet','ip':'10.0.0.2'}])
        row=self.send(e,'ctrl',[{'mac':MAC,'label':'Kid tablet'}])
        self.assertEqual(row['label_source'],'ctrl')
        self.send(e,'router',[])
        row=self.send(e,'ctrl',[{'mac':MAC}])
        self.assertNotIn('label',row);self.assertNotIn('label_source',row);self.assertEqual(row['ip'],'10.0.0.2')
    def test_value_of_an_unknown_source_is_cleared_by_any(self):
        e=core.Engine();e.sources={'a','b'}
        e.inventory[MAC]={'mac':MAC,'hostname':'h','hostname_source':'renamed','ip':'10.0.0.1','ip_source':'a'}
        row=self.send(e,'b',[{'mac':MAC}])
        self.assertEqual((row.get('hostname'),row['ip']),(None,'10.0.0.1'))
        self.assertNotIn('hostname_source',row)
    def test_wifi_attributes_from_the_last_station_record(self):
        e=core.Engine()
        aps=[{'id':'x','name':'wifi1','ssid':'Home','bridge':'br','vlan':10},{'id':'y','ssid':'Guest'}]
        row=self.send(e,'ap',None,['x','y'],aps)
        self.assertEqual((row['ssid'],row['interface'],row['source']),('Guest','y','ap'))
        self.assertNotIn('bridge',row);self.assertNotIn('vlan',row)
        row=self.send(e,'ap',None,['y','x'],aps)
        self.assertEqual((row['ssid'],row['interface'],row['bridge'],row['vlan']),('Home','wifi1','br','10'))
        row=self.send(e,'dhcp',[{'mac':MAC,'ip':'10.0.0.2'}])  # a lease elsewhere keeps the Wi-Fi attributes
        self.assertEqual((row['source'],row['ssid'],row['ip']),('ap','Home','10.0.0.2'))
        row=self.send(e,'ap',None,[],aps)  # away: kept
        self.assertEqual(row['ssid'],'Home')
    def test_first_hosts_source_until_a_station_record(self):
        e=core.Engine()
        row=self.send(e,'dhcp',[{'mac':MAC,'ip':'10.0.0.2'}]);self.assertEqual(row['source'],'dhcp')
        row=self.send(e,'other',[{'mac':MAC}]);self.assertEqual(row['source'],'dhcp')

class TestDeviceLabel(unittest.TestCase):
    def test_label_wins_then_host_name(self):
        self.assertEqual(core.device_label({'hostname':'android-1','label':' Аня '}),'Аня')
        self.assertEqual(core.device_label({'hostname':'android-1','label':''}),'android-1')
        self.assertEqual(core.device_label({'hostname':'','label':None}),'')
        self.assertEqual(core.device_label({}),'')
        self.assertEqual(core.device_label({'label':5,'hostname':['x']}),'')
        self.assertEqual(core.device_label({'label':None,'hostname':' h '}),'h')

class TestRedactor(unittest.TestCase):
    def test_consistent_pseudonyms_keep_relationships(self):
        r=redact.Redactor()
        out=r.walk({MAC:{'name':'Phone','ssids':['Дом'],'ip':'192.168.88.10'},'stations':[{'mac':MAC.lower(),'interface':'48:A9:8A:00:00:01'}]})
        fake=r.mac(MAC)
        self.assertEqual(list(out)[0],fake);self.assertEqual(out['stations'][0]['mac'],fake)
        self.assertEqual(out[fake]['name'],redact.REDACTED);self.assertEqual(out[fake]['ssids'],['ssid_1'])
        self.assertEqual(out[fake]['ip'],'ip_1');self.assertEqual(out['stations'][0]['interface'],'interface_1')
        self.assertEqual(r.walk({'ssid':'Дом'})['ssid'],'ssid_1')
    def test_interface_ids_pseudonymized_and_names_hidden(self):
        r=redact.Redactor()
        rows=r.walk([{'id':'Kitchen 5 GHz','name':'wifi1','ssid':'Home','publisher':'x','hostname':'h','label':'Аня','comment':'x'},
                     {'mac':MAC,'interface':'Kitchen 5 GHz'},{'id':'other'}])
        self.assertEqual(rows[0]['id'],'interface_1');self.assertEqual(rows[1]['interface'],'interface_1');self.assertEqual(rows[2]['id'],'interface_2')
        for key in ('name','publisher','hostname','label','comment'):self.assertEqual(rows[0][key],redact.REDACTED,key)
        self.assertNotIn('Kitchen',json.dumps(rows))
    def test_non_string_values_redacted(self):
        r=redact.Redactor();text=json.dumps(r.walk({'comment':['Аня'],'host_name':{'x':'Аня'},'label':['Аня'],'hostname':{'x':'Аня'},
            'ip':['10.1.2.3'],'ssid':['Дом-сеть'],'id':{'p':'10.9.9.9'},'name':5}),ensure_ascii=False)
        for secret in ('Аня','10.1.2.3','10.9.9.9'):self.assertNotIn(secret,text)
    def test_mac_forms_and_single_pass(self):
        r=redact.Redactor();r.learn_ssids(['168','Home','Home-5G','ome-5'])
        out=r.walk({'n':'if:AA:BB:CC:DD:EE:FF;aabbccddeeff;x10.168.0.1 Home-5G Home'})
        fake=r.mac(MAC)
        self.assertEqual(out['n'],f'if:{fake};{fake};x{r.ip("10.168.0.1")} {r.ssids["Home-5G"]} {r.ssids["Home"]}')
    def test_no_original_identifier_survives(self):
        r=redact.Redactor();text=json.dumps(r.walk({'devices':{MAC:{'name':'Аня','ssids':['Дом']}},'inv':{MAC:{'ip':'10.1.2.3','hostname':'h','label':'Аня'}},'note':'seen 10.1.2.3 at aa-bb-cc-dd-ee-ff'}),ensure_ascii=False)
        for secret in ('Аня','Дом','10.1.2.3',MAC,'aa-bb-cc-dd-ee-ff'):self.assertNotIn(secret,text)
    def test_ssid_scrubbed_from_bridges(self):
        r=redact.Redactor();r.learn_ssids(['Дом-5G','Дом','x'])
        rows=r.walk([{'id':'ap1','name':'wifi-Дом-5G','ssid':'Дом-5G','bridge':'br-Дом-5G'}])
        text=json.dumps(rows,ensure_ascii=False)
        self.assertNotIn('Дом',text);self.assertEqual(rows[0]['name'],redact.REDACTED)
        self.assertEqual(rows[0]['bridge'],'br-'+r.ssids['Дом-5G']);self.assertEqual(rows[0]['id'],'interface_1')
    def test_keys_that_redact_alike_are_kept(self):
        r=redact.Redactor();out=r.walk({'deadbeefdeadbeef00':1,'cafebabecafebabe00':2,'x':{'deadbeefdeadbeef00':3}})
        self.assertEqual(out,{redact.REDACTED:1,redact.REDACTED+'~2':2,'x':{redact.REDACTED:3}})
    def test_fake_macs_are_valid_and_distinct(self):
        r=redact.Redactor();fakes={r.mac(f'AA:BB:CC:DD:{i>>8:02X}:{i&255:02X}') for i in range(300)}
        self.assertEqual(len(fakes),300);self.assertTrue(all(core.MAC.fullmatch(f) for f in fakes))

    def test_mac_neighbours_client_id_and_long_hex(self):
        r=redact.Redactor();fake=r.mac(MAC)
        for raw in ('phoneAA:BB:CC:DD:EE:FF','deviceAABBCCDDEEFF','AA:BB:CC:DD:EE:FFbeef'):
            self.assertNotIn('EE',r.text(raw).replace(fake,''),raw)
        self.assertEqual(r.text('01:aa:bb:cc:dd:ee:ff'),'**:'+fake)
        self.assertEqual(r.text('AA-BB-CC-DD-EE-FF-10'),redact.REDACTED)
        out=r.text('AA-BB-CC-DD-EE-01-192.168.88.10')
        self.assertNotIn('168',out);self.assertNotIn('88.10',out)
        self.assertEqual(r.text('id deadbeefdeadbeef00'),'id '+redact.REDACTED)
        self.assertEqual(r.text('gw 192.168.001.010'),'gw '+r.ip('192.168.001.010'))
    def test_non_string_ssid_values_pseudonymized(self):
        r=redact.Redactor()
        out=json.dumps(r.walk({'ssid':['SecretNet'],'x':{'ssid':12345},'ssids':[['Deep']],'y':{'ssids':(67890,)},
                               'z':{'ssid':{'k':24680}},'w':{'ssids':13579}}))
        for secret in ('Secret','12345','Deep','67890','24680','13579'):self.assertNotIn(secret,out)
        data={'ssids':{'OakHome':True},'note':'OakHome'};r.learn_from(data)
        self.assertNotIn('OakHome',json.dumps(r.walk(data)))
    def test_ssids_learned_from_whole_output_first(self):
        r=redact.Redactor();data=[{'bridge':'cfg-Office'},{'stations':[{'ssid':'Office'}]}]
        r.learn_from(data);out=json.dumps(r.walk(data))
        self.assertNotIn('Office',out)
    def test_overlapping_matches_merge(self):
        r=redact.Redactor();r.learn_ssids(['Guest 10','AB-Home','Home-5G','168'])
        text=r.text('Guest 10.0.0.5 / AB-Home-5G / 10.168.0.1')
        for secret in ('10.0','Home','168','Guest'):self.assertNotIn(secret,text)
        self.assertEqual(text.split(' / ')[2],r.ip('10.168.0.1'))

    def test_ssid_case_variants_and_ip_next_to_digit(self):
        r=redact.Redactor();r.learn_ssids(['OakHome'])
        self.assertEqual(r.text('router-push-presence/oakhome br-OAKHOME'),'router-push-presence/ssid_1 br-ssid_1')
        self.assertNotIn('168.88',r.text('vlan10192.168.88.1'))

class TestGenerator(unittest.TestCase):
    MQTT={'base_topic':'t','broker':'b'}
    def lines(self,table='wifi',transport='mqtt',config=None):
        return generate_routeros.body(config or (self.MQTT if transport=='mqtt' else {'webhook_url':'http://h/api/webhook/x'}),'r',table,transport).split('\n')
    def line(self,needle,table='wifi',transport='mqtt'):
        found=[l for l in self.lines(table,transport) if needle in l];self.assertEqual(len(found),1,needle);return found[0]
    def test_payload_is_version_1(self):
        for table in ('wifi','wireless','capsman'):
            for transport,seconds in (('mqtt',10),('fetch',15)):
                out='\n'.join(self.lines(table,transport))
                self.assertIn(':local payload {"version"=1;"interval"=%d;"publisher"="routeros-%s 0.1";"complete"=$complete;"interfaces"=$interfaces;"stations"=$stations}'%(seconds,table),out)
                # field names of an earlier draft of the format; none may come back
                for old in ('adapter','registrations','devices','"available"','"profile"','"comment"=','"name"=[:tostr'):
                    self.assertNotIn(old,out)
                self.assertIn(':if ([:len $hosts]>0) do={ :set ($payload->"hosts") $hosts }',out)  # no lease: hosts left out
                self.assertIn('options=json.no-string-conversion',out)
    def test_interval_is_the_scheduler_period(self):
        for transport,config in (('mqtt',self.MQTT),('fetch',{'webhook_url':'http://h/api/webhook/x'})):
            seconds=generate_routeros.interval(transport)
            self.assertIn('"interval"=%d;'%seconds,generate_routeros.body(config,'r','wifi',transport))
            self.assertIn('interval=%ds start-time=startup'%seconds,generate_routeros.generate(config,'r',install=True,transport=transport))
            update=generate_routeros.generate(config,'r',transport=transport)  # an update brings the scheduler to the stated interval
            self.assertIn('/system scheduler set [find where name="presence-r"] interval=%ds'%seconds,update)
        self.assertEqual((generate_routeros.interval('mqtt'),generate_routeros.interval('fetch')),(10,15))
    def test_hosts_leave_out_empty_fields(self):
        line=self.line('/ip dhcp-server lease')
        self.assertIn('proplist=mac-address,address,host-name,comment where status="bound"',line)
        for key,prop in (('ip','address'),('hostname','host-name'),('label','comment')):
            self.assertIn(':set value [:tostr ($lease->"%s")]; :if ([:len $value]>0) do={ :set ($host->"%s") $value }'%(prop,key),line.replace(':local value',':set value'))
        self.assertIn(':if ([:len $mac]>0) do={ :local host {"mac"=$mac}',line)
        self.assertTrue(line.endswith('} on-error={}'))  # a failed lease read never makes the snapshot incomplete
    def test_interface_record_leaves_out_defaults_and_empty_text(self):
        out='\n'.join(self.lines())
        self.assertIn(':local record {"id"=$id;"ssid"=$ssid}',out)
        for line in (':if ($name!=$id) do={ :set ($record->"name") $name }',':if (($radio->"disabled")=true) do={ :set ($record->"enabled") false }',
                     ':if (!$running) do={ :set ($record->"running") false }',':if ([:len $bridge]>0) do={ :set ($record->"bridge") $bridge }',
                     ':if ([:len [:tostr $vlan]]>0) do={ :set ($record->"vlan") $vlan }'):
            self.assertIn(line,out)
    def test_proplists(self):
        expect={'wifi':'name,mac-address,master-interface,disabled,bound,configuration.ssid,inactive,configuration.mode,datapath.bridge,datapath.vlan-id',
                'wireless':'name,mac-address,master-interface,disabled,ssid,mode,vlan-mode,vlan-id',  # /interface wireless has no bound property
                'capsman':'name,mac-address,master-interface,disabled,bound,configuration.ssid,configuration'}  # /caps-man interface has no plain ssid property
        for table,fields in expect.items():
            self.assertTrue(self.line('print as-value proplist=name,',table).endswith(' print as-value proplist='+fields+']'),table)
    def test_capsman_inline_ssid_before_profile(self):
        out=self.lines('capsman')
        i=out.index(':local ssid [:tostr ($radio->"configuration.ssid")]')
        # An SSID set on the interface wins; the profile is read only when there is none.
        self.assertTrue(out[i+1].startswith(':if ([:len $ssid]=0) do={ :local profile ($radio->"configuration");'),out[i+1])
    def test_wifi_empty_mode_counts_as_ap(self):
        out=self.lines()
        i=out.index(':local mode [:tostr ($radio->"configuration.mode")]')
        self.assertEqual(out[i+1:i+3],[':if ([:len $mode]=0) do={ :set mode "ap" }',':local ap ($mode="ap" || $mode="ap-bridge" || $mode="bridge" || $mode="wds-slave")'])
        self.assertNotIn(':set mode "ap"','\n'.join(self.lines('wireless')))  # wireless always has a mode; an unread one is not known
    def test_running_per_table(self):
        self.assertEqual(self.line(':local running ','wifi'),':local running (($radio->"bound")=true && ($radio->"inactive")!=true)')
        self.assertEqual(self.line(':local running ','capsman'),':local running (($radio->"bound")=true)')
        self.assertEqual(self.line(':local running ','wireless'),':local running true')  # only a disabled master makes it false
        for table in ('wifi','wireless','capsman'):
            out='\n'.join(self.lines(table))
            self.assertIn(':if (($parent->"name")=$master && ($parent->"disabled")=true) do={ :set running false }',out)
            self.assertIn('$master!="none"',out)
            self.assertNotIn('($radio->"running")',out)  # the RouterOS running flag needs a client
    def test_wireless_vlan_needs_a_tagging_mode(self):
        line=self.line('vlanmode!=','wireless')
        self.assertIn('$vlanmode!="no-tag"',line);self.assertIn(':set ($record->"vlan") ($radio->"vlan-id")',line)
        self.assertNotIn('datapath.vlan-id','\n'.join(self.lines('wireless')))
        self.assertNotIn('"vlan"','\n'.join(self.lines('capsman')))
    def test_unlisted_station_interface_makes_the_snapshot_incomplete(self):
        for table in ('wifi','wireless','capsman'):
            out=self.lines(table)
            self.assertIn(':if ([:typeof $id]="str") do={ :set ($stations->[:len $stations]) {"mac"=[:tostr ($row->"mac-address")];"interface"=$id} } else={ :if ([:typeof ($other->$ifname)]="nothing") do={ :set complete false } }',out)
            self.assertIn('} on-error={ :set complete false }',out)
            known_other=':if (!$ap && [:len $mode]>0) do={ :set ($other->$name) true }'
            self.assertEqual(known_other in out,table!='capsman')  # only an interface read in a non-AP mode is skipped silently
        self.assertIn('print as-value proplist=mac-address,interface where authorized=yes]',self.line('registration-table print'))
    def test_size_limit_drops_hosts_then_stations(self):
        for transport,limit in (('mqtt',32000),('fetch',64000)):
            checks=[l for l in self.lines('wifi',transport) if l.startswith(':if ([:len $message]>')]
            self.assertEqual(len(checks),2)
            self.assertTrue(all(l.startswith(':if ([:len $message]>%d) do={'%limit) for l in checks))
            self.assertIn('"complete"=$complete;"interfaces"=$interfaces;"stations"=$stations}',checks[0]);self.assertNotIn('hosts',checks[0])
            self.assertIn('"complete"=false;"interfaces"=$interfaces;"stations"=[:toarray ""]}',checks[1])
    def test_minimum_routeros_is_checked_before_changing_anything(self):
        for install in (True,False):
            out=generate_routeros.generate(self.MQTT,'r',install=install)
            check=out.index(':do { :local check [:parse ":serialize to=json options=json.no-string-conversion value=1"]; :local result [$check] } on-error={ :error "RouterOS 7.17 or newer is needed" }')
            self.assertLess(check,out.index('/system script'))
            self.assertTrue(out.startswith(':if ([/system identity get name] = "r") do={ '))
    def test_mqtt_transport(self):
        out=generate_routeros.body(self.MQTT,'r')
        self.assertIn('\n:onerror e in={ /iot mqtt publish broker="b" topic="t/sources/r" message=$message retain=no } do={',out)
        self.assertNotIn('/tool fetch',out)
        self.assertEqual(out,generate_routeros.body(self.MQTT,'r','wifi','mqtt'))
        install=generate_routeros.generate(self.MQTT,'r',install=True)
        self.assertIn('interval=10s',install);self.assertEqual(install.count('policy=read,write,test'),2)
    def test_fetch_transport_posts_the_same_snapshot(self):
        config={'base_topic':'t','webhook_url':'http://ha.example.com:8123/api/webhook/abc123'}
        out=generate_routeros.body(config,'r','wireless','fetch')
        self.assertNotIn('/iot',out)
        self.assertIn('\n:onerror e in={ /tool fetch url="http://ha.example.com:8123/api/webhook/abc123" http-method=post http-header-field="Content-Type: application/json" http-data=$message output=none } do={',out)
        mqtt=generate_routeros.body(self.MQTT,'r','wireless')
        send=lambda s: s.split(':onerror e in={ ',1)[1].split(' } do={ :if',1)[0]
        same=lambda s: s.replace(send(s),'SEND').replace('"interval"=15','"interval"=10').replace('>64000','>32000').replace('% 40)','% 60)')
        self.assertEqual(same(out),same(mqtt))  # only the delivery, the interval, the size limit and the runs in 10 minutes differ
    def test_failed_send_is_logged_every_ten_minutes(self):
        sends={'mqtt':'/iot mqtt publish broker="b" topic="t/sources/r" message=$message retain=no',
               'fetch':'/tool fetch url="http://h/api/webhook/x" http-method=post http-header-field="Content-Type: application/json" http-data=$message output=none'}
        for transport,runs in (('mqtt',60),('fetch',40)):  # runs in 10 minutes
            config=self.MQTT if transport=='mqtt' else {'webhook_url':'http://h/api/webhook/x'}
            out=generate_routeros.body(config,'r','wifi',transport)
            # The script keeps no state between runs: a failed send is logged only when the run count is a multiple of
            # the runs in 10 minutes, never silently swallowed and never with the address.
            self.assertTrue(out.endswith('\n:onerror e in={ '+sends[transport]+' } do={ :if (([/system script get [find where name="presence-r"] run-count] % '
                                         +str(runs)+')=0) do={ :log warning ("presence-r: snapshot not sent: ".$e) } }'),out.rsplit('\n',1)[1])
            self.assertEqual(out.count(':onerror'),1)
            self.assertNotIn('/log find',out)
    def test_fetch_install_uses_fetch_policy_and_slower_interval(self):
        install=generate_routeros.generate({'base_topic':'t','webhook_url':'http://h/api/webhook/x'},'r',install=True,transport='fetch')
        self.assertIn('interval=15s',install);self.assertIn('policy=ftp,read,write,test',install)
        self.assertEqual(install.count('policy=ftp,read,write,test'),2)  # script and scheduler
    def test_mqtt_needs_a_broker_name(self):
        with self.assertRaises(KeyError): generate_routeros.body({'base_topic':'t'},'r')
    def test_update_keeps_the_transport(self):
        update=generate_routeros.generate({'base_topic':'t','webhook_url':'http://h/api/webhook/x'},'r',transport='fetch')
        self.assertIn('/tool fetch',update);self.assertNotIn('/iot',update)
        self.assertIn('/system script set',update);self.assertNotIn('/system script add',update);self.assertNotIn('policy=',update)
        self.assertIn('/iot mqtt publish',generate_routeros.generate(self.MQTT,'r'))
    def test_update_refuses_a_missing_scheduler_before_changing_anything(self):
        update=generate_routeros.generate(self.MQTT,'r')
        check=update.index(':if ([:len [/system scheduler find where name="presence-r"]] != 1) do={ :error "Expected one existing presence scheduler" }')
        self.assertLess(check,update.index('/system script set'))
        self.assertIn('/system scheduler set [find where name="presence-r"] interval=10s',update)
        self.assertNotIn('Expected one existing presence scheduler',generate_routeros.generate(self.MQTT,'r',install=True))
    def test_update_refuses_another_installed_transport_before_changing_anything(self):
        # An update keeps the policies of the installed transport (fetch also needs ftp), so a switch must stop.
        configs={'mqtt':self.MQTT,'fetch':{'webhook_url':'http://h/api/webhook/x'}}
        markers={'mqtt':'"/iot mqtt publish "','fetch':'"/tool fetch "'}
        for transport,other in (('mqtt','fetch'),('fetch','mqtt')):
            update=generate_routeros.generate(configs[transport],'r',transport=transport)
            check=update.index(':if ([:typeof [:find [/system script get [find where name="presence-r"] source] '+markers[transport]+']] != "num") do={ :error "Installed presence-r does not use --transport '
                               +transport+': remove its script and scheduler and generate with --install" }')
            self.assertLess(update.index('"Expected one existing presence scheduler"'),check)  # the script is known to exist
            self.assertLess(check,update.index('/system script set'))
            # What the check looks for is in an installed source of this transport and not in one of the other.
            marker=generate_routeros.SEND[transport];self.assertEqual('"'+marker+'"',markers[transport])
            self.assertIn(marker,generate_routeros.body(configs[transport],'r','wifi',transport))
            for table in ('wifi','wireless','capsman'): self.assertNotIn(marker,generate_routeros.body(configs[other],'r',table,other))
            self.assertNotIn(':typeof [:find',generate_routeros.generate(configs[transport],'r',install=True,transport=transport))
    def test_webhook_url_is_quoted_for_routeros(self):
        out=generate_routeros.body({'base_topic':'t','webhook_url':'http://h/a$b"c'},'r','wifi','fetch')
        self.assertIn('url="http://h/a\\24b\\22c"',out)
    def test_command_line_refuses_a_source_or_topic_home_assistant_cannot_accept(self):
        def run(config,source,*args):
            with tempfile.TemporaryDirectory() as d:
                path=pathlib.Path(d)/'config.json';path.write_text(json.dumps(config))
                return subprocess.run([sys.executable,'-B',str(root/'routeros/generate_routeros.py'),str(path),source,*args],capture_output=True,text=True)
        for config,source,message in (({'base_topic':'t','broker':'b'},'router home','the source (router identity) must consist of'),
                                      ({'broker':'b'},'r','--transport mqtt needs "base_topic"'),({'base_topic':'t/','broker':'b'},'r','--transport mqtt needs "base_topic"')):
            out=run(config,source)
            self.assertNotEqual(out.returncode,0,(config,source));self.assertIn(message,out.stderr);self.assertEqual(out.stdout,'')
        for config,args in (({'base_topic':'a/b-c','broker':'b'},()),({'webhook_url':'http://h/api/webhook/x'},('--transport','fetch'))):
            out=run(config,'router_home-1',*args)  # fetch needs no base_topic
            self.assertEqual(out.returncode,0,out.stderr);self.assertTrue(out.stdout.startswith(':if ([/system identity get name] = "router_home-1")'))
    def run_cli(self,path,*args):
        return subprocess.run([sys.executable,'-B',str(root/'routeros/generate_routeros.py'),str(path),'r',*args],capture_output=True,text=True)
    def test_command_line_reports_a_bad_configuration_without_a_traceback(self):
        with tempfile.TemporaryDirectory() as d:
            d=pathlib.Path(d)
            cases=[(d/'missing.json',None,(),'missing.json cannot be read'),(d/'bad.json','{"broker": ','','bad.json is not valid JSON'),
                   (d/'list.json','[]',(),'list.json must hold a JSON object'),
                   (d/'types.json','{"broker": 5, "base_topic": "t"}',(),'--transport mqtt needs "broker"'),
                   (d/'nourl.json','{}',('--transport','fetch'),'--transport fetch needs "webhook_url"'),
                   (d/'ftp.json','{"webhook_url": "ftp://h/x"}',('--transport','fetch'),'--transport fetch needs "webhook_url"'),
                   (d/'space.json','{"webhook_url": "http://h/x "}',('--transport','fetch'),'--transport fetch needs "webhook_url"'),
                   (d/'inner.json','{"webhook_url": "http://h/ x"}',('--transport','fetch'),'--transport fetch needs "webhook_url"'),
                   (d/'newline.json','{"webhook_url": "http://h/x\\n"}',('--transport','fetch'),'--transport fetch needs "webhook_url"'),
                   (d/'blank.json','{"broker": " ", "base_topic": "t"}',(),'--transport mqtt needs "broker"'),
                   (d/'surrogate.json','{"broker": "\\ud800", "base_topic": "t"}',(),'surrogate.json is not valid JSON'),
                   (d/'surrogate-url.json','{"webhook_url": "http://h/\\ud800"}',('--transport','fetch'),'surrogate-url.json is not valid JSON')]
            for path,content,args,message in cases:
                with self.subTest(path.name):
                    if content is not None: path.write_text(content)
                    out=self.run_cli(path,*(args or ()))
                    self.assertEqual(out.returncode,2,out.stderr);self.assertIn(message,out.stderr)
                    self.assertNotIn('Traceback',out.stderr);self.assertEqual(out.stdout,'')
    def test_example_configuration_needs_the_webhook_address_filled_in(self):
        out=self.run_cli(root/'routeros/config.example.json','--transport','fetch')
        self.assertEqual(out.returncode,2);self.assertIn('--transport fetch needs "webhook_url"',out.stderr)
        out=self.run_cli(root/'routeros/config.example.json')  # its MQTT values are usable as they are
        self.assertEqual(out.returncode,0,out.stderr);self.assertIn('broker=\\22homeassistant\\22 topic=\\22router-push-presence/sources/r\\22',out.stdout)
    def test_command_line_reads_utf16_and_utf8_with_bom(self):  # PowerShell 5.1 writes UTF-16, Notepad may add a BOM
        with tempfile.TemporaryDirectory() as d:
            for encoding in ('utf-16','utf-8-sig'):
                path=pathlib.Path(d)/'config.json';path.write_bytes(json.dumps({'base_topic':'t','broker':'b'}).encode(encoding))
                out=self.run_cli(path)
                self.assertEqual(out.returncode,0,(encoding,out.stderr))
            path.write_bytes('{"base_topic": "t", "broker": "b\ud800"}'.encode('utf-16-le','surrogatepass'))  # an unpaired surrogate
            out=self.run_cli(path)
            self.assertEqual(out.returncode,2);self.assertIn('config.json is not valid JSON',out.stderr);self.assertNotIn('Traceback',out.stderr)
    def test_command_line_writes_the_output_file_only_on_success(self):
        with tempfile.TemporaryDirectory() as d:
            d=pathlib.Path(d);config=d/'config.json';config.write_text(json.dumps(self.MQTT))
            printed=self.run_cli(config,'--install')
            for flag in ('-o','--output'):
                rsc=d/('presence'+flag+'.rsc')
                out=self.run_cli(config,'--install',flag,str(rsc))
                self.assertEqual((out.returncode,out.stdout,out.stderr),(0,'',''))
                self.assertEqual(rsc.read_bytes(),printed.stdout.encode('utf-8'))
                self.assertTrue(rsc.read_bytes().endswith(b' } else={ :error "Wrong router" }\n'))
            rsc=d/'fetch.rsc'
            out=self.run_cli(config,'--transport','fetch','-o',str(rsc))
            self.assertEqual(out.returncode,2);self.assertFalse(rsc.exists())
            out=self.run_cli(config,'-o',str(d/'no-such-folder'/'x.rsc'))
            self.assertEqual(out.returncode,2);self.assertIn('cannot be written',out.stderr);self.assertNotIn('Traceback',out.stderr)
            out=self.run_cli(config,'-o',str(d))  # a folder: the temporary file is removed again
            self.assertEqual(out.returncode,2);self.assertIn('cannot be written',out.stderr);self.assertNotIn('Traceback',out.stderr)
            self.assertEqual(sorted(f.name for f in d.iterdir() if f.name.startswith('.')),[])
    @unittest.skipUnless(hasattr(__import__('signal'),'SIGHUP'),'POSIX signals')
    def test_signal_during_write_removes_the_temporary_file(self):
        # TERM or HUP while the output is written: the temporary file holds the webhook address.
        code=('import os,runpy,signal,sys,time\nreal=os.replace;sig=getattr(signal,sys.argv.pop())\n'
              'def replace(a,b): os.kill(os.getpid(),sig); time.sleep(1); real(a,b)\n'
              'os.replace=replace;path=sys.argv[1];del sys.argv[1];runpy.run_path(path,run_name="__main__")\n')
        for name in ('SIGTERM','SIGHUP'):
            with self.subTest(name),tempfile.TemporaryDirectory() as d:
                d=pathlib.Path(d);config=d/'config.json';config.write_text(json.dumps(self.MQTT))
                out=subprocess.run([sys.executable,'-B','-c',code,str(root/'routeros/generate_routeros.py'),str(config),'r','-o',str(d/'x.rsc'),name],capture_output=True,text=True)
                self.assertEqual(out.returncode,128+getattr(__import__('signal'),name),out.stderr)
                self.assertEqual(sorted(f.name for f in d.iterdir()),['config.json'])
    def test_command_line_output_names(self):
        with tempfile.TemporaryDirectory() as d:
            d=pathlib.Path(d);config=d/'config.json';config.write_text(json.dumps(self.MQTT));original=config.read_bytes()
            out=self.run_cli(config,'-o',str(config))  # would overwrite the secret configuration
            self.assertEqual(out.returncode,2);self.assertIn('is the configuration file',out.stderr);self.assertEqual(config.read_bytes(),original)
            out=self.run_cli(config,'-o','')
            self.assertEqual(out.returncode,2);self.assertIn('-o needs a file name',out.stderr)
            out=self.run_cli(config,'-o','-')
            self.assertEqual((out.returncode,out.stdout),(0,self.run_cli(config).stdout));self.assertFalse((d/'-').exists())
    def test_generated_script_is_ascii(self):
        for table in ('wifi','wireless','capsman'):
            for install in (True,False):
                generate_routeros.generate({'base_topic':'Дом','broker':'брокер'},'r',table,install).encode('ascii')

if __name__=='__main__':unittest.main()

class TestTranslations(unittest.TestCase):
    """CONTRIBUTING: en.json is strings.json byte for byte; ru.json has the same keys and placeholders."""
    D=root/'custom_components/router_push_presence'
    def flat(self,d,p=''):
        out={}
        for k,v in d.items():
            out.update(self.flat(v,p+k+'.') if isinstance(v,dict) else {p+k:v})
        return out
    def test_english_is_strings(self):
        self.assertEqual((self.D/'translations/en.json').read_bytes(),(self.D/'strings.json').read_bytes())
    def test_russian_matches(self):
        import re
        s=self.flat(json.loads((self.D/'strings.json').read_text()));r=self.flat(json.loads((self.D/'translations/ru.json').read_text()))
        self.assertEqual(sorted(r),sorted(s))
        holes=lambda t: sorted(re.findall(r'\{\w+\}',t)) if isinstance(t,str) else t
        for key in s:
            self.assertEqual(holes(r[key]),holes(s[key]),key)
