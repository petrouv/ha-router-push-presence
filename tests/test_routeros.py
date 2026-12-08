import json,pathlib,subprocess,sys,tempfile,unittest
root=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'routeros'));import generate_routeros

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
