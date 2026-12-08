"""Run openwrt/presence-publisher.sh in official OpenWrt rootfs containers.

The containers run the real busybox, uci, jshn and uclient-fetch; only ubus is replaced, by
ubus-stub.sh answering from per-scenario files, because a container has no ubusd and no radios.
Every snapshot is POSTed to a listener on this machine and fed to core.Engine.snapshot, which
must accept it. The snapshots of all OpenWrt versions must be byte-identical; with --save they
become tests/fixtures/openwrt/<scenario>.json, which tests/test_openwrt.py checks.

With --mqtt (or --mqtt-only) it installs mosquitto_pub and a mosquitto broker from the
OpenWrt feeds in a fresh container and publishes every scenario with a password, then over TLS
(cafile, capath, the system CAs, a client certificate), and checks the failures: wrong
password, broker down, a broker that never answers, wrong CA, wrong name, TLS to a plain
port, TLS with the -nossl client. The broker's log must show QoS 1, retain 0, the topic and
client id presence-<source>; every payload must be accepted by core.Engine.snapshot.

Usage: .venv/bin/python -B openwrt/tests/harness.py [--save] [--mqtt | --mqtt-only] [tag ...]
Needs docker and the images openwrt/rootfs:aarch64_generic-<tag> (pulled with
--platform linux/aarch64_generic); --mqtt also needs network access and the Python package
cryptography (installed with Home Assistant). Every container started is removed at the end.
OPENWRT_MIRROR=<url> (e.g. https://mirror-03.infra.openwrt.org) takes the packages from that
mirror instead of downloads.openwrt.org, whose CDN can fail on package files alone.
"""
import argparse,http.server,importlib.util,json,os,pathlib,re,socket,subprocess,threading,time

root=pathlib.Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('presence_core',root/'custom_components/router_push_presence/core.py')
core=importlib.util.module_from_spec(spec);spec.loader.exec_module(core)
TAGS=['23.05.6','24.10.8','25.12.6']
MIRROR=os.environ.get('OPENWRT_MIRROR','').rstrip('/')
SECRET='s3cr3t-hook-7f1c'  # must never show up in anything the publisher prints or logs
FIXTURES=root/'tests/fixtures/openwrt'
LOOP='^/bin/sh /usr/bin/presence-publisher run'  # the loop and its run subshell, not "sh -c ..."

# --- Router state per scenario ---------------------------------------------------------------

WIRELESS='''config wifi-device 'radio0'
	option type 'mac80211'
	option path 'platform/soc/18000000.wifi'
	option band '2g'
	option channel '1'
	option htmode 'HE20'
	option country 'DE'
{radio0_extra}
config wifi-device 'radio1'
	option type 'mac80211'
	option path 'platform/soc/18000000.wifi+1'
	option band '5g'
	option channel '36'
	option htmode 'HE80'
	option country 'DE'
{radio1_extra}
config wifi-iface 'default_radio0'
	option device 'radio0'
	option network 'lan'
	option mode 'ap'
	option ssid {ssid0}
	option encryption 'sae-mixed'
	option key 'not-sent-anywhere'
{iface0_extra}
config wifi-iface 'default_radio1'
	option device 'radio1'
	option network 'lan'
	option mode 'ap'
	option ssid 'Home'
	option encryption 'sae-mixed'
	option key 'not-sent-anywhere'
{iface1_extra}
config wifi-iface
	option device 'radio1'
	option network 'guest'
	option mode 'ap'
	option ssid 'Guest'
	option encryption 'psk2'
	option key 'not-sent-anywhere'

config wifi-iface 'wwan'
	option device 'radio0'
	option network 'wwan'
	option mode 'sta'
	option ssid 'Upstream'
	option encryption 'psk2'
	option key 'not-sent-anywhere'
{more}'''

DHCP='''config dnsmasq
	option domainneeded '1'
	option localise_queries '1'
	option local '/lan/'
	option domain 'lan'
	option authoritative '1'
	option leasefile '/tmp/dhcp.leases'
	option localservice '1'

config dhcp 'lan'
	option interface 'lan'
	option start '100'
	option limit '150'
	option leasetime '12h'
	option dhcpv4 'server'

config odhcpd 'odhcpd'
	option maindhcp '{maindhcp}'
	option leasefile '/tmp/hosts/odhcpd'
	option leasetrigger '/usr/sbin/odhcpd-update'

config host
	option name 'Anna-phone'
	option mac '3C:22:FB:10:20:30'
	option ip '192.168.1.23'

config host
	option name 'Dock'
	list mac 'aa:bb:cc:00:00:03'
	list mac 'aa:bb:cc:00:00:04'

config host
	option name 'Printer'
	option mac 'aa:bb:cc:00:00:09'

config host
	option name 'Off'
	option mac 'aa:bb:cc:00:00:0a'
	option enable '0'
'''

LEASES='''1763560000 3c:22:fb:10:20:30 192.168.1.23 iPhone 01:3c:22:fb:10:20:30
1763560100 aa:bb:cc:00:00:02 192.168.1.24 * 01:aa:bb:cc:00:00:02
1763560200 aa:bb:cc:00:00:03 192.168.1.25 laptop *
1763560300 AA:BB:CC:00:00:05 192.168.1.26 tv *
duid 00:01:00:01:2c:5f:aa:bb:cc:dd:ee:ff
1763560400 1234567890 fd00::1:5 phone6 00:01:00:01:2c:5f:11:22:33:44:55:66
'''

def radio(name,up,ifaces,disabled=False):
    return {'up':up,'pending':False,'autostart':True,'disabled':disabled,'retry_setup_failed':False,
        'config':{'path':'platform/soc','band':'2g' if name=='radio0' else '5g','country':'DE'},
        'interfaces':[dict({'section':sec,'config':{'mode':mode,'ssid':ssid,'network':['lan'],'encryption':'psk2'},'vlans':[],'stations':[]},**({'ifname':ifn} if ifn else {})) for sec,ifn,mode,ssid in ifaces]}

def status(state='ENABLED',ssid='Home',freq=2412):
    return {'status':state,'bssid':'02:00:00:00:00:01','ssid':ssid,'freq':freq,'channel':1,'op_class':81,'beacon_interval':100,'phy':'phy0','rrm':{'neighbor_report_tx':0},'wnm':{'bss_transition':False},'airtime':{'time':0,'time_tx':0,'time_rx':0,'utilization':0}}

def client(authorized=True):
    return {'auth':True,'assoc':True,'authorized':authorized,'preauth':False,'wds':False,'wmm':True,'ht':True,'vht':False,'he':True,'wps':False,'mfp':authorized,'rrm':[0,0,0,0,0],'extended_capabilities':[0,0,0,0,0,0,0,64],'aid':1,'bytes':{'rx':100,'tx':200},'airtime':{'rx':1,'tx':2},'packets':{'rx':1,'tx':2},'rate':{'rx':1000,'tx':2000},'signal':-50,'capabilities':{}}

def clients(macs,freq=2412):
    return {'freq':freq,'clients':{m:client(a) for m,a in macs}}

def base():
    """The normal state: two radios up, three access points running, one client mode link."""
    s={'wireless':dict(radio0_extra='',radio1_extra='',ssid0="'Home'",iface0_extra='',iface1_extra='',more=''),
        'dhcp':dict(maindhcp='0'),'leases':LEASES,'config':{},
        'ubus':{'network.wireless.status':{'radio0':radio('radio0',True,[('default_radio0','phy0-ap0','ap','Home'),('wwan','phy0-sta0','sta','Upstream')]),
                    'radio1':radio('radio1',True,[('default_radio1','phy1-ap0','ap','Home'),('{anon}','phy1-ap1','ap','Guest')])},
            'hostapd.phy0-ap0.get_status':status(),'hostapd.phy1-ap0.get_status':status(freq=5180),'hostapd.phy1-ap1.get_status':status(ssid='Guest',freq=5180),
            'hostapd.phy0-ap0.get_clients':clients([('3c:22:fb:10:20:30',True),('aa:bb:cc:00:00:02',False)]),
            'hostapd.phy1-ap0.get_clients':clients([('AA:BB:CC:00:00:05',True)],5180),
            'hostapd.phy1-ap1.get_clients':clients([('aa:bb:cc:00:00:03',True)],5180)},
        'list':['hostapd.phy0-ap0','hostapd.phy1-ap0','hostapd.phy1-ap1']}
    return s

def scenarios():
    out={}
    out['normal']=base()
    s=base()  # the owner switched off one access point and the whole 2.4 GHz radio
    s['wireless'].update(radio0_extra="\toption disabled '1'",iface1_extra="\toption disabled '1'")
    st=s['ubus']['network.wireless.status']
    st['radio0']=radio('radio0',False,[('wwan',None,'sta','Upstream')],disabled=True)
    st['radio1']['interfaces']=st['radio1']['interfaces'][1:]  # netifd leaves disabled sections out
    for k in ['hostapd.phy0-ap0.get_status','hostapd.phy0-ap0.get_clients','hostapd.phy1-ap0.get_status','hostapd.phy1-ap0.get_clients']: del s['ubus'][k]
    s['list']=['hostapd.phy1-ap1']
    out['disabled']=s
    s=base()  # radio1 failed to come up: no interface names, no hostapd objects
    st=s['ubus']['network.wireless.status']
    st['radio1']=radio('radio1',False,[('default_radio1',None,'ap','Home'),('{anon}',None,'ap','Guest')])
    for k in list(s['ubus']):
        if k.startswith('hostapd.phy1'): del s['ubus'][k]
    s['list']=['hostapd.phy0-ap0']
    out['down']=s
    s=base()  # radio1 waits out the DFS channel check; one BSS exists but has no hostapd object yet
    s['ubus']['hostapd.phy1-ap0.get_status']=status('DFS',freq=5260)
    s['ubus']['hostapd.phy1-ap0.get_clients']=clients([],5260)
    del s['ubus']['hostapd.phy1-ap1.get_status'];del s['ubus']['hostapd.phy1-ap1.get_clients']
    s['list']=['hostapd.phy0-ap0','hostapd.phy1-ap0']
    out['dfs']=s
    s=base()  # one station list times out
    del s['ubus']['hostapd.phy0-ap0.get_clients'];s['ubus']['hostapd.phy0-ap0.get_clients.rc']=7
    out['clients_fail']=s
    s=base()  # one hostapd status read times out: running unknown, not false
    del s['ubus']['hostapd.phy1-ap0.get_status'];s['ubus']['hostapd.phy1-ap0.get_status.rc']=7
    out['status_fail']=s
    s=base()  # netifd does not answer
    del s['ubus']['network.wireless.status'];s['ubus']['network.wireless.status.rc']=7
    out['wireless_fail']=s
    s=base()  # an access point without SSID has a client: it cannot be listed
    s['wireless']['more']="\nconfig wifi-iface 'hidden'\n\toption device 'radio0'\n\toption mode 'ap'\n\toption ssid ''\n"
    s['ubus']['network.wireless.status']['radio0']['interfaces'].append(radio('radio0',True,[('hidden','phy0-ap1','ap','')])['interfaces'][0])
    s['ubus']['hostapd.phy0-ap1.get_status']=status(ssid='')
    s['ubus']['hostapd.phy0-ap1.get_clients']=clients([('aa:bb:cc:00:00:07',True)])
    s['list'].append('hostapd.phy0-ap1')
    out['unlisted']=s
    s=base()  # a BSS hostapd runs outside netifd, with nobody on it: still complete
    s['ubus']['hostapd.wlan9.get_clients']=clients([('aa:bb:cc:00:00:08',False)])
    s['list'].append('hostapd.wlan9')
    out['foreign_idle']=s
    s=base()  # one section on both radios
    s['wireless']['more']="\nconfig wifi-iface 'iot'\n\tlist device 'radio0'\n\tlist device 'radio1'\n\toption mode 'ap'\n\toption ssid 'IoT'\n"
    st=s['ubus']['network.wireless.status']
    st['radio0']['interfaces'].append(radio('radio0',True,[('iot','phy0-ap1','ap','IoT')])['interfaces'][0])
    st['radio1']['interfaces'].append(radio('radio1',True,[('iot','phy1-ap2','ap','IoT')])['interfaces'][0])
    s['ubus'].update({'hostapd.phy0-ap1.get_status':status(ssid='IoT'),'hostapd.phy1-ap2.get_status':status(ssid='IoT'),
        'hostapd.phy0-ap1.get_clients':clients([('aa:bb:cc:00:00:0b',True)]),'hostapd.phy1-ap2.get_clients':clients([])})
    s['list']+=['hostapd.phy0-ap1','hostapd.phy1-ap2']
    out['multiradio']=s
    s=base()  # text: an SSID that is not UTF-8 and characters JSON must escape
    s['wireless']['ssid0']=b"'Caf\xe9 \"5\" \\ /'"
    s['leases']=LEASES.replace(' tv ',' TV\\"x ')
    out['text']=s
    s=base()  # odhcpd serves DHCPv4
    s['dhcp']['maindhcp']='1';s['leases']=''
    s['ubus']['dhcp.ipv4leases']={'device':{'br-lan':{'leases':[
        {'mac':'3c22fb102030','hostname':'iPhone','accept-reconf':False,'reqopts':'1,121,3','flags':['bound'],'address':'192.168.1.23','valid':43000},
        {'mac':'aabbcc000002','hostname':'','accept-reconf':False,'flags':['bound'],'address':'192.168.1.24','valid':43000},
        {'mac':'AABBCC000005','hostname':'tv','accept-reconf':False,'flags':['bound','static'],'address':'192.168.1.26','valid':-1}]}}}
    out['odhcpd']=s
    s=base()  # the list of hostapd objects cannot be read: an unlisted BSS is not checked
    s['ubus']['list.rc']=10
    out['list_fail']=s
    s=base()  # a vendor driver: netifd sets the access points up, hostapd has no ubus objects
    for k in list(s['ubus']):
        if k.startswith('hostapd.'): del s['ubus'][k]
    s['list']=[]
    out['no_hostapd']=s
    s=base()  # 25.12: hostapd also authenticates a wired port (802.1X); its clients are not stations
    s['ubus']['hostapd.lan1.get_status']={'driver':'wired','status':'ENABLED','iface':'lan1'}
    s['ubus']['hostapd.lan1.get_clients']={'clients':{'aa:bb:cc:00:00:0c':{'authorized':True}}}
    s['list'].append('hostapd.lan1')
    out['wired']=s
    s=base()  # a router without Wi-Fi
    s['wireless']=None
    out['nowifi']=s
    s=base()  # hosts switched off
    s['config']={'hosts':'0'}
    out['nohosts']=s
    return out

# --- Listener ----------------------------------------------------------------------------------

class Listener(http.server.BaseHTTPRequestHandler):
    requests=[]
    def log_message(self,*a): pass
    def do_POST(self):
        if self.headers.get('Transfer-Encoding','').lower()=='chunked':
            body=b''
            while True:
                n=int(self.rfile.readline().split(b';')[0],16)
                if not n: self.rfile.readline();break
                body+=self.rfile.read(n);self.rfile.readline()
        else: body=self.rfile.read(int(self.headers.get('Content-Length',0)))
        Listener.requests.append({'path':self.path,'headers':dict(self.headers),'body':body,'time':time.monotonic()})
        if self.path.endswith('/hang'): time.sleep(20)
        reason='interval is not an integer from 1 to 300' if self.path.endswith('/reject') else core.Engine().snapshot('openwrt',body,time.monotonic())
        out=(reason or '').encode()
        self.send_response(400 if reason else 200)
        self.send_header('Content-Type','text/plain; charset=utf-8');self.send_header('Content-Length',str(len(out)));self.end_headers()
        self.wfile.write(out)

# --- Containers ------------------------------------------------------------------------------

def sh(name,script,data=None,check=True,timeout=60):
    r=subprocess.run(['docker','exec','-i',name,'sh','-c',script],input=data,capture_output=True,timeout=timeout)
    if check and r.returncode: raise AssertionError('%s: %s exited %d: %s'%(name,script[:60],r.returncode,r.stderr.decode(errors='replace')[-500:]))
    return r

def put(name,path,data,mode='644'):
    sh(name,'mkdir -p %s && cat > %s && chmod %s %s'%(path.rsplit('/',1)[0] or '/',path,mode,path),data if isinstance(data,bytes) else data.encode())

def start(tag,name=None):
    name=name or 'presence-openwrt-harness-'+tag
    subprocess.run(['docker','rm','-f',name],capture_output=True)
    subprocess.run(['docker','run','-d','--rm','--name',name,'--cap-add','NET_ADMIN','--add-host','host.docker.internal:host-gateway',
        '--platform','linux/aarch64_generic','openwrt/rootfs:aarch64_generic-'+tag,'sleep','1800'],check=True,capture_output=True)
    put(name,'/usr/bin/presence-publisher',(root/'openwrt/presence-publisher.sh').read_bytes(),'755')
    put(name,'/etc/init.d/presence-publisher',(root/'openwrt/presence-publisher.init').read_bytes(),'755')
    put(name,'/usr/local/bin/ubus',(root/'openwrt/tests/ubus-stub.sh').read_bytes(),'755')
    sh(name,'mkdir -p /var/lock')  # opkg and procd.sh want it; a booted router has it
    # Network devices the publisher reads its bridge from (a dummy stands in for each BSS).
    sh(name,'ip link add br-lan type bridge; ip link add br-guest type bridge; for i in phy0-ap0 phy1-ap0 phy1-ap1 phy0-sta0; do ip link add $i type dummy; done; '
        'ip link set phy0-ap0 master br-lan; ip link set phy1-ap0 master br-lan; ip link set phy1-ap1 master br-guest')
    return name

def configure(name,tag,s,url,transport='webhook',extra=None):
    sh(name,'rm -rf /stub /etc/config/wireless /tmp/dhcp.leases /var/run/presence-publisher; mkdir /stub')
    anon=''
    if s['wireless'] is not None:
        w=WIRELESS.encode()
        for k,v in s['wireless'].items(): w=w.replace(('{%s}'%k).encode(),v if isinstance(v,bytes) else v.encode())
        put(name,'/etc/config/wireless',w)
        # netifd names an unnamed section as uci show does on 23.05 and 24.10, by its
        # content-dependent cfgXXXXXX name on 25.12.
        show=sh(name,'uci %s show wireless'%('-X' if tag.startswith('25.') else '')).stdout.decode(errors='replace')
        anon=[l.split('.')[1].split('=')[0] for l in show.splitlines() if l.endswith('=wifi-iface')][2]
    put(name,'/etc/config/dhcp',DHCP.format(**s['dhcp']))
    if s['leases']: put(name,'/tmp/dhcp.leases',s['leases'])
    for k,v in s['ubus'].items():
        if k.endswith(('.rc','.hang')) or k=='delay': put(name,'/stub/'+k,str(v))
        else: put(name,'/stub/%s.json'%k,json.dumps(v).replace('{anon}',anon))
    put(name,'/stub/list.txt',''.join(l+'\n' for l in s['list']))
    conf={'enabled':'1','transport':transport,'webhook_url':url,**s['config'],**(extra or {})}
    put(name,'/etc/config/presence_publisher',"config publisher 'main'\n"+''.join("\toption %s '%s'\n"%kv for kv in conf.items()),'600')

def secret_free(name,*texts):
    leak=[t for t in texts if SECRET.encode() in (t if isinstance(t,bytes) else t.encode())]
    leak+=[f for f in sh(name,'ls /var/run/presence-publisher 2>/dev/null',check=False).stdout.decode().split()
        if f!='mosquitto_pub' and SECRET.encode() in sh(name,'cat /var/run/presence-publisher/'+f,check=False).stdout]
    assert not leak,'the webhook secret leaked: %r'%leak[:1]

def run_tag(tag,port,results,notes):
    name=start(tag)
    try:
        url='http://host.docker.internal:%d/api/webhook/%s'%(port,SECRET)
        header=sh(name,'uclient-fetch --help 2>&1 | grep -q -- --header',check=False).returncode==0
        for scen,s in scenarios().items():
            configure(name,tag,s,url)
            n=len(Listener.requests)
            r=sh(name,'presence-publisher once',check=False)
            secret_free(name,r.stdout,r.stderr)
            assert r.returncode==0,(tag,scen,r.returncode,r.stderr.decode(errors='replace'))
            got=Listener.requests[n:]
            assert len(got)==1,(tag,scen,len(got))
            req=got[0]
            assert req['headers'].get('Transfer-Encoding')=='chunked' and 'Content-Length' not in req['headers'],(tag,req['headers'])
            ctype=req['headers'].get('Content-Type')
            assert ctype==('application/json' if header else 'application/x-www-form-urlencoded'),(tag,ctype)
            assert core.Engine().snapshot('openwrt',req['body'],0.0) is None,(tag,scen)
            dump=sh(name,'presence-publisher dump').stdout
            assert dump.rstrip(b'\n')==req['body'].rstrip(b'\n'),(tag,scen,'dump differs from the POST')
            results.setdefault(scen,{})[tag]=req['body']
        # 400 from the receiver: logged once with the reason, the address never.
        configure(name,tag,scenarios()['normal'],url+'/reject')
        r=sh(name,'presence-publisher once; echo rc=$?; cat /var/run/presence-publisher/last',check=False)
        secret_free(name,r.stdout,r.stderr)
        last=r.stdout.decode()
        assert 'rc=1' in last and 'HTTP error 400' in last,(tag,last)
        notes.append('%s: 400 -> %r'%(tag,last.splitlines()[-1]))
        # A receiver that never answers: the send ends inside the period.
        configure(name,tag,scenarios()['normal'],url+'/hang',extra={'interval':'6'})
        t=time.monotonic();r=sh(name,'presence-publisher once; echo rc=$?; cat /var/run/presence-publisher/last',check=False);took=time.monotonic()-t
        secret_free(name,r.stdout,r.stderr)
        assert took<6 and b'rc=1' in r.stdout and b'accepted' not in r.stdout,(tag,'hung send',took,r.stdout)
        notes.append('%s: hanging receiver, interval 6 -> once took %.1f s: %r'%(tag,took,r.stdout.decode().splitlines()[-1]))
        # hostapd does not answer: collecting is cut at half the interval, the send gets the rest,
        # and the whole run stays inside the interval (protocol 3.5).
        s=scenarios()['normal']
        for k in [k for k in s['ubus'] if k.endswith('.get_status')]: s['ubus'][k+'.hang']=1;del s['ubus'][k]
        configure(name,tag,s,url+'/hang',extra={'interval':'5'})
        n=len(Listener.requests);t=time.monotonic()
        r=sh(name,'presence-publisher once; echo rc=$?',check=False);took=time.monotonic()-t
        calls=sh(name,'cat /stub/calls.log').stdout.decode()
        got=Listener.requests[n:]
        assert took<5 and b'rc=1' in r.stdout and len(got)==1,(tag,'slow hostapd',took,r.stdout,len(got))
        body=core.parse_payload(got[0]['body'])
        assert body['complete'] is False and all('running' not in i for i in body['interfaces'][:1]),(tag,body)
        notes.append('%s: hostapd hangs, receiver hangs, interval 5 -> once took %.1f s; ubus calls: %s'%(tag,took,
            '; '.join(l for l in calls.splitlines() if 'get_status' in l or 'list' in l)))
        # Every ubus call and the list take 0.25 s and do answer: at interval 5 collecting may use
        # its whole first half (2.5 s), so nothing is skipped and the snapshot is complete.
        s=scenarios()['normal'];s['ubus']['delay']=25
        configure(name,tag,s,url,extra={'interval':'5'})
        n=len(Listener.requests);t=time.monotonic()
        r=sh(name,'presence-publisher once; echo rc=$?',check=False);took=time.monotonic()-t
        calls=sh(name,'cat /stub/calls.log').stdout.decode().splitlines()
        got=Listener.requests[n:]
        assert took<5 and b'rc=0' in r.stdout and len(got)==1,(tag,'slow ubus',took,r.stdout,len(got))
        body=core.parse_payload(got[0]['body'])
        assert body['complete'] is True,(tag,'slow ubus: incomplete',calls)
        notes.append('%s: every ubus call 0.25 s, interval 5 -> once took %.1f s, %d calls, complete'%(tag,took,len(calls)))
        # No time left to send: nothing is POSTed and the log says why. The run takes its start
        # (START) before its first ubus call, network.wireless status, which begins well inside the
        # first half of the interval (2.5 s at interval 5) and, with a delay of 4 s, answers no
        # earlier than START + 4 s: the delay is a busy wait on /proc/uptime that ubus -t does not
        # cut (a router too slow to answer within its budget), and a slow machine can only lengthen
        # it. Every later call and the list then find the first half over and are not made. The send
        # may last until half a second before the end of the interval, START + 4.5 s, in whole
        # seconds rounded down: from START + 4 s on that is 0, so there is no send, whatever the
        # machine. A machine too slow to begin the first call within 2.5 s would make no call at
        # all; the check of the calls below fails then rather than passing by chance.
        s=scenarios()['normal'];s['ubus']['delay']=400
        configure(name,tag,s,url,extra={'interval':'5'})
        n=len(Listener.requests);t=time.monotonic()
        r=sh(name,'presence-publisher once; echo rc=$?; cat /var/run/presence-publisher/last',check=False);took=time.monotonic()-t
        secret_free(name,r.stdout,r.stderr)
        calls=sh(name,'cat /stub/calls.log').stdout.decode().splitlines()
        out=r.stdout.decode()
        assert len(calls)==1 and calls[0].startswith('call network.wireless status'),(tag,'no time to send: ubus calls',calls)
        assert 'rc=1' in out and out.rstrip().endswith('webhook: no time was left to send in this interval'),(tag,'no time to send',out)
        assert len(Listener.requests)==n,(tag,'no time to send, yet POSTed')
        notes.append('%s: first ubus call answers after 4 s, interval 5 -> once took %.1f s, nothing sent: %r'%(tag,took,out.splitlines()[-1]))
        # Stopped while a send hangs (procd sends SIGTERM to the loop shell only): the run ends
        # with it, nothing is left behind.
        configure(name,tag,scenarios()['normal'],url+'/hang',extra={'interval':'6'})
        sh(name,'(presence-publisher run >/dev/null 2>&1 &)')
        for _ in range(50):
            if 'uclient-fetch' in sh(name,'ps w').stdout.decode(): break
            time.sleep(0.1)
        t=time.monotonic()
        sh(name,'kill -TERM $(pgrep -f "%s" | head -n 1)'%LOOP)  # the loop, as procd does
        for _ in range(50):
            ps=sh(name,'ps w | awk \'$4 != "Z"\'').stdout.decode()  # sleep as PID 1 reaps nothing
            if 'presence-publisher' not in ps and 'uclient-fetch' not in ps: break
            time.sleep(0.1)
        took=time.monotonic()-t
        assert 'presence-publisher' not in ps and 'uclient-fetch' not in ps,(tag,'left after SIGTERM',ps)
        notes.append('%s: SIGTERM during a hanging send -> loop, run and uclient-fetch gone after %.1f s'%(tag,took))
        # 'once' while the loop's run is sending waits for it (one lock for both).
        n=len(Listener.requests)
        sh(name,'(presence-publisher run >/dev/null 2>&1 &)')
        for _ in range(50):
            if len(Listener.requests)>n: break
            time.sleep(0.1)
        sh(name,'presence-publisher once',check=False)
        sh(name,'kill $(pgrep -f "%s")'%LOOP,check=False)
        times=[q['time'] for q in Listener.requests[n:n+2]]
        assert len(times)==2 and times[1]-times[0]>3,(tag,'once overlapped the loop',times)
        notes.append('%s: once during a hanging loop send -> POSTed %.1f s after the loop run'%(tag,times[1]-times[0]))
        for _ in range(50):
            if 'presence-publisher' not in sh(name,'ps w | awk \'$4 != "Z"\'').stdout.decode(): break
            time.sleep(0.1)
        # The service loop: start-to-start period, first run at once, one run at a time.
        configure(name,tag,scenarios()['normal'],url,extra={'interval':'5'})
        n=len(Listener.requests);t=time.monotonic()
        sh(name,'(presence-publisher run >/dev/null 2>&1 &)')
        time.sleep(16.5)
        ps=sh(name,'ps w').stdout.decode()
        sh(name,'kill $(pgrep -f "%s")'%LOOP,check=False)
        times=[q['time']-t for q in Listener.requests[n:]]
        assert len(times)>=3 and times[0]<3 and all(3.8<b-a<5.3 for a,b in zip(times,times[1:])),(tag,times)
        assert ps.count('presence-publisher run')<=2,(tag,ps)  # the loop and at most its subshell
        notes.append('%s: loop, interval 5: POST at %s s'%(tag,', '.join('%.1f'%x for x in times)))
        # A configuration error is reported, not sent.
        configure(name,tag,scenarios()['normal'],'ftp://x')
        r=sh(name,'presence-publisher once',check=False)
        assert r.returncode==1 and b'webhook_url' in r.stderr,(tag,r.stderr)
        # The shipped example leaves the address empty (a placeholder would get 200 from Home Assistant).
        put(name,'/etc/config/presence_publisher',(root/'openwrt/presence_publisher.config').read_bytes(),'600')
        r=sh(name,'presence-publisher once',check=False)
        assert r.returncode==1 and b'webhook_url is not set' in r.stderr,(tag,r.stderr)
        # The init script starts the loop only when enabled; sysupgrade keeps what docs/openwrt.md lists.
        sh(name,'mkdir -p /var/lock && /etc/init.d/presence-publisher enable && ls /etc/rc.d/S99presence-publisher && printf "%s\\n" /usr/bin/presence-publisher /etc/init.d/presence-publisher /etc/rc.d/S99presence-publisher >> /etc/sysupgrade.conf')
        tar=sh(name,'sysupgrade -b /tmp/backup.tgz >/dev/null 2>&1; tar tzf /tmp/backup.tgz').stdout.decode().split()
        want=['usr/bin/presence-publisher','etc/init.d/presence-publisher','etc/rc.d/S99presence-publisher','etc/config/presence_publisher']
        assert all(w in tar for w in want),(tag,[w for w in want if w not in tar])
        mode=sh(name,"uci set presence_publisher.main.interval=20 && uci commit presence_publisher && ls -l /etc/config/presence_publisher").stdout.decode()
        assert mode.startswith('-rw-------'),(tag,mode)
        notes.append('%s: sysupgrade -b keeps %s; uci commit keeps mode 600'%(tag,', '.join(want)))
    finally:
        subprocess.run(['docker','rm','-f',name],capture_output=True)

# --- MQTT --------------------------------------------------------------------------------------

def test_certs():
    """A CA, a server certificate for localhost and 127.0.0.1, a client certificate, and an
    unrelated CA: PEM certificate and key per name."""
    import datetime,ipaddress
    from cryptography import x509
    from cryptography.x509.oid import NameOID,ExtendedKeyUsageOID
    from cryptography.hazmat.primitives import hashes,serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    now=datetime.datetime.now(datetime.timezone.utc);made={}
    def make(cn,key,issuer,ikey,ca,san=None,eku=None):
        b=(x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,cn)])).issuer_name(issuer)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now-datetime.timedelta(days=1)).not_valid_after(now+datetime.timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=ca,path_length=None),critical=True))
        if ca: b=b.add_extension(x509.KeyUsage(False,False,False,False,False,True,True,False,False),critical=True).add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()),critical=False)
        else: b=b.add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ikey.public_key()),critical=False).add_extension(x509.ExtendedKeyUsage(eku),critical=False)
        if san: b=b.add_extension(x509.SubjectAlternativeName(san),critical=False)
        return b.sign(ikey,hashes.SHA256())
    for ca in ['ca','wrongca']:
        k=ec.generate_private_key(ec.SECP256R1());n=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'presence test '+ca)])
        made[ca]=(make('presence test '+ca,k,n,k,True),k)
    cac,cak=made['ca']
    k=ec.generate_private_key(ec.SECP256R1())
    made['server']=(make('localhost',k,cac.subject,cak,False,[x509.DNSName('localhost'),x509.IPAddress(ipaddress.ip_address('127.0.0.1'))],[ExtendedKeyUsageOID.SERVER_AUTH]),k)
    k=ec.generate_private_key(ec.SECP256R1())
    made['client']=(make('presence',k,cac.subject,cak,False,None,[ExtendedKeyUsageOID.CLIENT_AUTH]),k)
    return {n:(c.public_bytes(serialization.Encoding.PEM),k.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.TraditionalOpenSSL,serialization.NoEncryption()))
        for n,(c,k) in made.items()}

def subject_hash(pem):
    """OpenSSL's X509_NAME_hash (the <hash>.0 file name in a capath directory), for names of
    plain text attributes: SHA-1 of the canonical encoding, first 4 bytes little-endian."""
    import hashlib
    from cryptography import x509
    def der(tag,body):
        n=len(body)
        return bytes([tag])+(bytes([n]) if n<128 else bytes([0x80|(n.bit_length()+7)//8])+n.to_bytes((n.bit_length()+7)//8,'big'))+body
    def oid(s):
        p=[int(x) for x in s.split('.')];out=bytes([p[0]*40+p[1]])
        for v in p[2:]:
            b=[v&0x7f];v>>=7
            while v: b.append(0x80|(v&0x7f));v>>=7
            out+=bytes(reversed(b))
        return der(6,out)
    enc=b''.join(der(0x31,b''.join(der(0x30,oid(a.oid.dotted_string)+der(12,' '.join(a.value.split()).lower().encode())) for a in rdn))
        for rdn in x509.load_pem_x509_certificate(pem).subject.rdns)
    return '%08x'%int.from_bytes(hashlib.sha1(enc).digest()[:4],'little')

class SlowBroker:
    """Accepts TCP connections and never answers: a broker that hangs."""
    def __init__(self):
        self.sock=socket.create_server(('0.0.0.0',0));self.port=self.sock.getsockname()[1];self.accepted=[];self.conns=[]
        threading.Thread(target=self.serve,daemon=True).start()
    def serve(self):
        while True:
            try: c,_=self.sock.accept()
            except OSError: return
            self.conns.append(c);self.accepted.append(time.monotonic())
    def close(self):
        for c in self.conns+[self.sock]: c.close()

MQTT_TOPIC='presence/test/sources/openwrt'
PUBLISHED=r'Received PUBLISH from (\S+) \(d0, q(\d), r(\d), m\d+, \'([^\']*)\''  # mosquitto's log
BROKER_CONF='''per_listener_settings true
log_dest file /tmp/broker.log
log_type all
listener 1883 127.0.0.1
allow_anonymous false
password_file /etc/mosquitto/passwd
acl_file /etc/mosquitto/acl
listener 8883 127.0.0.1
allow_anonymous false
password_file /etc/mosquitto/passwd
cafile /etc/mosquitto/tls/ca.crt
certfile /etc/mosquitto/tls/server.crt
keyfile /etc/mosquitto/tls/server.key
listener 8884 127.0.0.1
allow_anonymous true
cafile /etc/mosquitto/tls/ca.crt
certfile /etc/mosquitto/tls/server.crt
keyfile /etc/mosquitto/tls/server.key
require_certificate true
'''
# On port 1883 the publisher may write presence/test/# only: another topic is refused in the PUBACK.
BROKER_ACL='''user presence
topic write presence/test/#
user reader
topic read presence/#
'''
# Every process's command line and environment, for the secret check while mosquitto_pub runs.
PROCESSES='ps w; for p in $(ls /proc | grep -x "[0-9]*"); do tr "\\0" " " < /proc/$p/cmdline; echo; tr "\\0" "\\n" < /proc/$p/environ; done 2>/dev/null; true'

def run_mqtt(tag,results,notes):
    """MQTT with the real mosquitto_pub from the OpenWrt feeds and a mosquitto broker in the same
    container: password, TLS (cafile, capath, system CAs, client certificate) and the failures.
    Every received message is checked on the broker side (topic, QoS 1, not retained, client id)
    and fed to core.Engine.snapshot, which must accept it."""
    name=start(tag)
    slow=SlowBroker()
    apk=tag.startswith('25.')
    try:
        # mosquitto-ssl is the broker (a -nossl broker cannot check passwords). The -nossl client
        # first: it conflicts with libmosquitto-ssl, which only the -ssl client brings.
        if MIRROR:  # the same files and signatures, from an official mirror
            sh(name,"sed -i 's#https://downloads.openwrt.org#%s#' %s"%(MIRROR,
                '/etc/apk/repositories.d/*.list /etc/apk/repositories 2>/dev/null; true' if apk else '/etc/opkg/distfeeds.conf'))
        pm='apk update && apk add mosquitto-client-nossl mosquitto-ssl' if apk else 'opkg update && opkg install mosquitto-client-nossl mosquitto-ssl'
        r=sh(name,pm+' >/tmp/install.log 2>&1',check=False,timeout=300)
        assert r.returncode==0,(tag,'package install failed',sh(name,'tail -n 3 /tmp/install.log',check=False).stdout.decode())
        certs=test_certs()
        for n,(c,k) in certs.items():
            put(name,'/etc/mosquitto/tls/%s.crt'%n,c);put(name,'/etc/mosquitto/tls/%s.key'%n,k,'600')
        sh(name,'mkdir -p /etc/presence-publisher/certs && cd /etc/mosquitto/tls && cp ca.crt wrongca.crt client.crt client.key /etc/presence-publisher/ && '
            'cp ca.crt /etc/presence-publisher/certs/%s.0 && chown -R mosquitto /etc/mosquitto/tls'%subject_hash(certs['ca'][0]))
        # The publisher's password is the secret; the watching subscriber logs in as another user,
        # so the secret is on no command line of the test either. A space in it must survive.
        sh(name,'touch /etc/mosquitto/passwd && mosquitto_passwd -b /etc/mosquitto/passwd presence "pw %s" && mosquitto_passwd -b /etc/mosquitto/passwd reader reader '
            '&& chown mosquitto /etc/mosquitto/passwd && chmod 600 /etc/mosquitto/passwd && echo "127.0.0.1 broker.test" >> /etc/hosts'%SECRET)
        put(name,'/etc/mosquitto/test.conf',BROKER_CONF);put(name,'/etc/mosquitto/acl',BROKER_ACL)
        sh(name,'chown mosquitto /etc/mosquitto/acl && touch /tmp/broker.log && chown mosquitto /tmp/broker.log && (mosquitto -c /etc/mosquitto/test.conf -d) && sleep 1')
        # MQTT v5 with retain-as-published shows the publisher's retain flag (v3.1.1 clears it on
        # the way to an existing subscription).
        sh(name,"(mosquitto_sub -h 127.0.0.1 -u reader -P reader -V 5 --retain-as-published -q 1 -t 'presence/#' -F '%r %q %t %x' > /tmp/sub.out 2>&1 &); sleep 1")
        base={'source':'openwrt','base_topic':'presence/test','broker':'127.0.0.1','username':'presence','password':'pw '+SECRET}
        seen=[0]
        def received(want):
            """The messages the subscriber got since the last call, each checked and accepted."""
            for _ in range(30):
                lines=sh(name,'cat /tmp/sub.out').stdout.decode().splitlines()[seen[0]:]
                if len(lines)>=want: break
                time.sleep(0.1)
            if not want: time.sleep(0.5);lines=sh(name,'cat /tmp/sub.out').stdout.decode().splitlines()[seen[0]:]
            seen[0]+=len(lines)
            out=[]
            for l in lines:
                retain,qos,topic,hexed=l.split(' ')
                payload=bytes.fromhex(hexed)
                assert (retain,qos,topic)==('0','1',MQTT_TOPIC),(tag,'received',retain,qos,topic)
                assert core.Engine().snapshot('openwrt',payload,0.0,retained=retain=='1') is None,(tag,payload[:200])
                out.append(payload)
            assert len(out)==want,(tag,'messages',len(out),want)
            return out
        def once(conf,want_rc=0):
            """One 'once' with the normal state: its last line (the log text or the error)."""
            configure(name,tag,scenarios()['normal'],'',transport='mqtt',extra=conf)
            r=sh(name,'presence-publisher once; echo rc=$?; cat /var/run/presence-publisher/last 2>/dev/null',check=False)
            secret_free(name,r.stdout,r.stderr)
            assert ('rc=%d'%want_rc).encode() in r.stdout,(tag,r.stdout,r.stderr)  # conf holds the secret
            return (r.stderr if want_rc and r.stderr else r.stdout).decode().strip().splitlines()[-1]
        # Every scenario over MQTT: the same bytes as the webhook POST (at its interval), accepted
        # by the receiver.
        for scen,s in scenarios().items():
            configure(name,tag,s,'',transport='mqtt',extra=dict(base,interval='15'))
            r=sh(name,'presence-publisher once',check=False)
            secret_free(name,r.stdout,r.stderr)
            assert r.returncode==0,(tag,scen,r.stderr,sh(name,'cat /var/run/presence-publisher/last',check=False).stdout)
            payload,=received(1)
            want=results[scen][tag] if scen in results else (FIXTURES/(scen+'.json')).read_bytes()  # --mqtt-only: the fixture
            assert payload.rstrip(b'\n')==want.rstrip(b'\n'),(tag,scen,'MQTT payload differs from the POST or fixture',payload[:300])
        # The broker's own record: client id presence-<source>, clean session, QoS 1, retain 0,
        # the topic, and the user; and nothing retained for a new subscriber.
        log=sh(name,'cat /tmp/broker.log').stdout.decode()
        pubs=re.findall(PUBLISHED,log)
        assert len(pubs)==len(scenarios()) and set(pubs)=={('presence-openwrt','1','0',MQTT_TOPIC)},(tag,pubs[:3])
        assert re.search(r"as presence-openwrt \(p5, c1, k\d+, u'presence'\)",log),(tag,'connect line')
        r=sh(name,"mosquitto_sub -h 127.0.0.1 -u reader -P reader -t 'presence/#' -W 2 -C 1",check=False)
        assert r.stdout==b'',(tag,'a retained message is stored',r.stdout[:100])
        # The options file and its directory are root's only; the secret is in nothing else.
        modes=sh(name,'ls -ld /var/run/presence-publisher /var/run/presence-publisher/mosquitto_pub').stdout.decode().split('\n')
        assert modes[0].startswith('drwx------') and modes[1].startswith('-rw-------'),(tag,modes)
        notes.append('%s: mqtt (-nossl): %d scenarios on %s, QoS 1, retain 0, client presence-openwrt, payload = POST, accepted; nothing retained'%(tag,len(pubs),MQTT_TOPIC))
        # 'once' with settings the loop has not reloaded (another source, so another topic and
        # client id): 'once' publishes with the new ones, the loop keeps all of its own.
        configure(name,tag,scenarios()['normal'],'',transport='mqtt',extra=dict(base,interval='5'))
        sh(name,': > /tmp/broker.log; (presence-publisher run >/dev/null 2>&1 &)')
        def pubs_now(n):
            for _ in range(80):
                got=re.findall(PUBLISHED,sh(name,'cat /tmp/broker.log').stdout.decode())
                if len(got)>=n: return got
                time.sleep(0.1)
            return got
        pubs_now(1)
        put(name,'/etc/config/presence_publisher',"config publisher 'main'\n"+''.join("\toption %s '%s'\n"%kv for kv in
            {'enabled':'1','transport':'mqtt',**scenarios()['normal']['config'],**dict(base,source='second',interval='5')}.items()),'600')
        r=sh(name,'presence-publisher once',check=False)
        assert r.returncode==0,(tag,'once with new settings',r.stderr)
        got=pubs_now(3)
        sh(name,'kill -TERM $(pgrep -f "%s" | head -n 1)'%LOOP,check=False)
        time.sleep(0.5)
        seen[0]=len(sh(name,'cat /tmp/sub.out').stdout.decode().splitlines())
        want_once=('presence-second','1','0','presence/test/sources/second')
        assert want_once in got and set(got)-{want_once}=={('presence-openwrt','1','0',MQTT_TOPIC)} and got.index(want_once)<len(got)-1,(tag,'loop after once',got)
        notes.append("%s: mqtt: once with another source while the loop runs -> once on %s, the loop stays presence-openwrt on %s"%(tag,want_once[3],MQTT_TOPIC))
        # Failures: each logged once with a fixed text, the password never.
        texts=[]
        texts.append(once(dict(base,password='wrong'),1))
        assert texts[-1]=='mqtt: Connection error: Not authorized',(tag,texts[-1])
        texts.append(once(dict(base,port='1999'),1))
        assert texts[-1]=='mqtt: Error: Connection refused',(tag,texts[-1])
        texts.append(once(dict(base,cafile='/etc/presence-publisher/ca.crt'),1))
        assert texts[-1]=='presence-publisher: TLS needs mosquitto-client-ssl instead of mosquitto-client-nossl',(tag,texts[-1])
        texts.append(once(dict(base,username=''),1))
        assert texts[-1]=='presence-publisher: password needs username',(tag,texts[-1])
        # A topic the broker's ACL denies: mosquitto_pub exits with 0, the PUBACK says why.
        texts.append(once(dict(base,base_topic='presence/denied'),1))
        assert texts[-1]=='mqtt: the broker refused the message (Not authorized)',(tag,texts[-1])
        assert received(0)==[]
        log=sh(name,'cat /tmp/broker.log').stdout.decode()
        assert "Denied PUBLISH from presence-openwrt" in log,(tag,'no ACL denial in the broker log')
        # A broker that accepts the connection and never answers: the send ends inside the interval,
        # and the password is on no command line and in no environment while it waits.
        conf=dict(base,broker='host.docker.internal',port=str(slow.port),interval='6')
        configure(name,tag,scenarios()['normal'],'',transport='mqtt',extra=conf)
        sh(name,'(presence-publisher once > /tmp/once.out 2>&1; echo rc=$? >> /tmp/once.out) > /dev/null 2>&1 &')
        t=time.monotonic()
        for _ in range(50):
            if slow.accepted: break
            time.sleep(0.1)
        procs=sh(name,PROCESSES).stdout
        assert b'mosquitto_pub -V mqttv5 -q 1' in procs and SECRET.encode() not in procs,(tag,'password on a command line or in an environment')
        for _ in range(80):
            out=sh(name,'cat /tmp/once.out').stdout.decode()
            if 'rc=' in out: break
            time.sleep(0.1)
        took=time.monotonic()-t
        last=sh(name,'cat /var/run/presence-publisher/last').stdout.decode().strip()
        assert 'rc=1' in out and took<6 and re.fullmatch(r'mqtt: no answer in \d seconds',last),(tag,'slow broker',took,out,last)
        texts.append(last)
        # The loop and 'once' against that broker: one connection at a time; SIGTERM ends it all.
        n=len(slow.accepted)
        sh(name,'(presence-publisher run >/dev/null 2>&1 &)')
        for _ in range(50):
            if len(slow.accepted)>n: break
            time.sleep(0.1)
        sh(name,'presence-publisher once',check=False)
        gap=slow.accepted[n+1]-slow.accepted[n] if len(slow.accepted)>n+1 else 0
        assert gap>3,(tag,'once overlapped the loop over MQTT',slow.accepted[n:])
        sh(name,'kill -TERM $(pgrep -f "%s" | head -n 1)'%LOOP,check=False)
        for _ in range(50):
            ps=sh(name,'ps w | awk \'$4 != "Z"\'').stdout.decode()
            if 'presence-publisher' not in ps and 'mosquitto_pub' not in ps: break
            time.sleep(0.1)
        assert 'presence-publisher' not in ps and 'mosquitto_pub' not in ps,(tag,'left after SIGTERM',ps)
        notes.append('%s: mqtt failures -> %s; slow broker, interval 6: once took %.1f s; once during a hanging loop publish connected %.1f s later; SIGTERM ends loop and mosquitto_pub'%(
            tag,' | '.join(repr(x) for x in texts),took,gap))
        # TLS needs the -ssl client (it replaces -nossl and its library).
        pm='apk del mosquitto-client-nossl && apk add mosquitto-client-ssl' if apk else 'opkg remove mosquitto-client-nossl libmosquitto-nossl && opkg install mosquitto-client-ssl'
        r=sh(name,pm+' >/tmp/install.log 2>&1',check=False,timeout=300)
        assert r.returncode==0,(tag,'mosquitto-client-ssl install failed',sh(name,'tail -n 3 /tmp/install.log',check=False).stdout.decode())
        seen[0]=len(sh(name,'cat /tmp/sub.out').stdout.decode().splitlines())
        sh(name,': > /tmp/broker.log')
        ok=[]
        for label,conf in [('cafile (port 8883 by default)',dict(base,cafile='/etc/presence-publisher/ca.crt')),
                ('capath',dict(base,capath='/etc/presence-publisher/certs')),
                ('client certificate',{'source':'openwrt','base_topic':'presence/test','broker':'localhost','port':'8884',
                    'cafile':'/etc/presence-publisher/ca.crt','certfile':'/etc/presence-publisher/client.crt','keyfile':'/etc/presence-publisher/client.key'})]:
            once(conf);received(1);ok.append(label)
        # tls '1' alone: the system CAs of ca-bundle (the test CA added to it for this check).
        sh(name,'cp /etc/ssl/certs/ca-certificates.crt /tmp/bundle && cat /etc/mosquitto/tls/ca.crt >> /etc/ssl/certs/ca-certificates.crt')
        once(dict(base,tls='1'));received(1);ok.append("tls '1' with the system CAs")
        sh(name,'cp /tmp/bundle /etc/ssl/certs/ca-certificates.crt')
        log=sh(name,'cat /tmp/broker.log').stdout.decode()
        ports=re.findall(r'New connection from 127\.0\.0\.1:\d+ on port (\d+)',log)
        assert ports==['8883','8883','8884','8883'],(tag,ports)
        pubs=re.findall(PUBLISHED,log)
        assert len(pubs)==4 and set(pubs)=={('presence-openwrt','1','0',MQTT_TOPIC)},(tag,pubs)
        texts=[]
        handshake='mqtt: TLS handshake failed (Error: Protocol error)'
        for label,conf,want in [('wrong CA',dict(base,cafile='/etc/presence-publisher/wrongca.crt'),handshake),
                ('a name the certificate lacks',dict(base,broker='broker.test',cafile='/etc/presence-publisher/ca.crt'),handshake),
                ('system CAs without the test CA',dict(base,tls='1'),handshake),
                ('no client certificate',dict(base,port='8884',cafile='/etc/presence-publisher/ca.crt'),'mqtt: Error: The connection was lost'),
                # Depending on the version, OpenSSL fails the handshake or sees the connection end.
                ('TLS to a plain port',dict(base,tls='1',port='1883'),(handshake,'mqtt: Error: The connection was lost'))]:
            texts.append(once(conf,1))
            assert texts[-1] in (want if isinstance(want,tuple) else (want,)),(tag,label,texts[-1])
        texts.append(once(dict(base,cafile='/nonexistent.crt'),1))
        assert texts[-1]=='presence-publisher: a TLS file (cafile, certfile or keyfile) cannot be read',(tag,texts[-1])
        assert received(0)==[]
        notes.append('%s: mqtt over TLS (-ssl): %s published, QoS 1, retain 0, accepted; wrong CA, wrong name, system CAs without the CA -> %r; '
            'no client certificate -> %r; TLS to a plain port -> %r; missing cafile -> %r'%(tag,', '.join(ok),texts[0],texts[3],texts[4],texts[-1]))
    finally:
        slow.close()
        subprocess.run(['docker','rm','-f',name],capture_output=True)

def main():
    p=argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('tags',nargs='*',default=TAGS);p.add_argument('--save',action='store_true');p.add_argument('--mqtt',action='store_true',help='also test MQTT (installs packages from downloads.openwrt.org)')
    p.add_argument('--mqtt-only',action='store_true',help='only the MQTT tests; payloads are compared with the fixtures')
    a=p.parse_args()
    server=http.server.ThreadingHTTPServer(('0.0.0.0',0),Listener)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    results,notes={},[]
    for tag in a.tags:
        if not a.mqtt_only: run_tag(tag,server.server_address[1],results,notes)
        if a.mqtt or a.mqtt_only: run_mqtt(tag,results,notes)
    for scen,by in results.items():
        bodies=set(by.values())
        assert len(bodies)==1,(scen,'differs between versions',{t:b[:120] for t,b in by.items()})
        if a.save:
            FIXTURES.mkdir(parents=True,exist_ok=True)
            (FIXTURES/(scen+'.json')).write_bytes(next(iter(bodies)).rstrip(b'\n')+b'\n')
    server.shutdown()
    print('\n'.join(notes))
    if results: print('ok: %d scenarios on %s, identical snapshots, all accepted by core.Engine'%(len(results),', '.join(a.tags)))
    if a.mqtt or a.mqtt_only: print('ok: mqtt on %s'%', '.join(a.tags))

if __name__=='__main__':
    main()
