"""Scenarios and a stand-in for the Keenetic RCI, for keenetic/presence-publisher.sh.

The answers are modelled on anonymised dumps from a real Keenetic (the test fixtures of
salatmaster/keenetic-mcp: show associations, show interface, show ip hotspot), on the
show rc interface fixture of vasmarfas/networkhelm, and on the error forms RCI is documented
to give: 404 with an empty body for a path it does not know, 200 with
{"status": [{"status": "error", ...}]} for a command that failed. No answer here was captured
on a router for this project: docs/keenetic.md, section Not tested on a Keenetic, says what
that means.

Usage: python3 -B keenetic/tests/rci_stub.py [--save]
Runs every scenario through the script (sh, curl and jq of this machine) and prints the
snapshots; --save writes them to tests/fixtures/keenetic/<scenario>.json, which
tests/test_keenetic.py checks.
"""
import copy,http.server,json,os,pathlib,shutil,subprocess,sys,tempfile,threading,time

root=pathlib.Path(__file__).resolve().parents[2]
SCRIPT=root/'keenetic/presence-publisher.sh'
FIXTURES=root/'tests/fixtures/keenetic'
SECRET='s3cr3t-hook-7f1c'  # must never show up in anything the publisher prints or logs
PSK='not-sent-anywhere'    # the Wi-Fi key in show rc interface, which must never be copied

# --- Router state ------------------------------------------------------------------------

def base():
    rc={
        'GigabitEthernet0':{'up':True},
        'WifiMaster0':{'compatibility':[{'annex':'BGN'}],'channel':{'width':'40-below'},'up':True},
        'WifiMaster0/AccessPoint0':{'ssid':'Home','authentication':{'wpa-psk':{'psk':PSK}},'encryption':{'enable':True,'wpa2':True},'up':True},
        'WifiMaster0/AccessPoint1':{'ssid':'Guest','authentication':{'wpa-psk':{'psk':PSK}},'up':True},
        'WifiMaster0/AccessPoint2':{'ssid':'Spare'},  # switched off: no "up"
        'WifiMaster0/WifiStation0':{'up':False},
        'WifiMaster1':{'up':True},
        'WifiMaster1/AccessPoint0':{'ssid':'Home','description':'Kitchen','authentication':{'wpa-psk':{'psk':PSK}},'up':True},
        'Bridge0':{'description':'Home network','up':True},
        'Bridge1':{'description':'Guest network','up':True},
    }
    iface={
        'GigabitEthernet0':{'id':'GigabitEthernet0','type':'GigabitEthernet','link':'up','state':'up'},
        'WifiMaster0':{'id':'WifiMaster0','type':'WifiMaster','description':'','link':'up','state':'up','hwstate':'on','channel':6},
        'WifiMaster0/AccessPoint0':{'id':'WifiMaster0/AccessPoint0','index':0,'interface-name':'AccessPoint','type':'AccessPoint','description':'',
            'link':'up','connected':'yes','state':'up','group':'Bridge0','usedby':['Bridge0'],'mac':'02:00:00:00:00:01','ssid':'Home'},
        'WifiMaster0/AccessPoint1':{'id':'WifiMaster0/AccessPoint1','type':'AccessPoint','link':'up','connected':'yes','state':'up',
            'group':'Bridge1','usedby':['Bridge1'],'mac':'02:00:00:00:00:02','ssid':'Guest'},
        'WifiMaster0/AccessPoint2':{'id':'WifiMaster0/AccessPoint2','type':'AccessPoint','link':'down','state':'down','mac':'02:00:00:00:00:03','ssid':'Spare'},
        'WifiMaster0/WifiStation0':{'type':'WifiStation','ap':'02:00:00:00:00:0a','state':'down','link':'down','description':''},
        'WifiMaster1':{'id':'WifiMaster1','type':'WifiMaster','description':'','link':'up','state':'up','channel':36},
        'WifiMaster1/AccessPoint0':{'id':'WifiMaster1/AccessPoint0','type':'AccessPoint','link':'up','connected':'yes','state':'up',
            'global':False,'mac':'02:00:00:00:00:11','ssid':'Home'},  # not in a bridge
    }
    def sta(mac,ap,auth=True,**kw): return {'mac':mac,'ap':ap,'psm':False,'authenticated':auth,'txrate':65,'uptime':894,'rssi':-37,'mode':'11ac','security':'wpa2-psk',**kw}
    assoc={'station':[
        sta('3c:22:fb:10:20:30','WifiMaster1/AccessPoint0'),
        sta('aa:bb:cc:00:00:05','WifiMaster0/AccessPoint0'),
        sta('aa:bb:cc:00:00:03','WifiMaster0/AccessPoint1'),
        sta('aa:bb:cc:00:00:02','WifiMaster0/AccessPoint0',False),  # still joining
    ]}
    def host(mac,ip,hostname,name,registered,active,**kw):
        h={'mac':mac,'via':mac,'ip':ip,'ip6':[],'hostname':hostname,'name':name,'mws-backhaul':False,'registered':registered,'access':'permit','active':active,**kw}
        if active: h.update(link='up',interface={'id':'Bridge0','name':'Home','description':'Home network'})
        return h
    hotspot={'host':[
        host('3c:22:fb:10:20:30','192.168.1.23','iPhone','Anna-phone',True,True,ssid='Home',ap='WifiMaster1/AccessPoint0'),
        host('aa:bb:cc:00:00:05','192.168.1.26','tv','',False,True),
        host('aa:bb:cc:00:00:02','192.168.1.24','','',False,True),
        host('aa:bb:cc:00:00:04','0.0.0.0','','Printer',True,False),        # registered, offline
        host('aa:bb:cc:00:00:06','0.0.0.0','laptop','laptop',True,False),   # the name only repeats the host name
        host('aa:bb:cc:00:00:07','0.0.0.0','old-phone','',False,False),     # neither registered nor active
        host('AA-BB-CC-00-00-08','192.168.1.28','Dock','',False,True),      # another MAC notation
        host('not-a-mac','192.168.1.29','x','',False,True),
    ]}
    return {'show/rc/interface':rc,'show/interface':iface,'show/associations':assoc,
        'show/mws/member':(404,b''),'show/ip/hotspot':hotspot}

ERROR={'status':[{'status':'error','code':'6553609','ident':'Network::Interface::Base','message':'unable to find (empty).'}]}

def scenarios():
    out={}
    def scen(name):
        s=base();out[name]=s;return s
    scen('normal')
    s=scen('one_station');s['show/associations']={'station':s['show/associations']['station'][0]}  # an object, not an array
    s=scen('empty');s['show/associations']={}
    s=scen('auth_text');st=s['show/associations']['station']
    st[0]['authenticated']='yes';st[1].pop('authenticated');st[2]['authenticated']='1';st[3]['authenticated']='no'
    s=scen('switched_off');s['show/rc/interface']['WifiMaster1'].pop('up')  # the 5 GHz radio is off
    s['show/rc/interface']['WifiMaster0/AccessPoint1'].pop('up')
    s['show/associations']['station']=[x for x in s['show/associations']['station'] if x['ap']=='WifiMaster0/AccessPoint0']
    s=scen('rc_fail');s['show/rc/interface']=(500,b'')
    s=scen('associations_fail');s['show/associations']='hang'
    s=scen('associations_error');s['show/associations']=ERROR
    s=scen('associations_404');s['show/associations']=(404,b'')
    s=scen('malformed');s['show/associations']=(200,b'{"station":[{"mac":"3c:22:fb:10:20:30","ap":"WifiMa')
    s=scen('unknown_ap');s['show/associations']['station'].append({'mac':'aa:bb:cc:00:00:09','ap':'WifiMaster2/AccessPoint0','authenticated':True})
    s=scen('no_ssid');s['show/rc/interface']['WifiMaster0/AccessPoint1']['ssid']=''
    s=scen('bad_station');s['show/associations']['station'].append({'mac':'zz:bb:cc:00:00:09','ap':'WifiMaster0/AccessPoint0','authenticated':True})
    s=scen('mesh');s['show/mws/member']=[{'cid':'0b3c1f9e-0000-0000-0000-000000000001','mac':'02:00:00:00:00:21','ip':'192.168.1.3','model':'Extender','associations':2}]
    s=scen('mesh_backhaul');s['show/ip/hotspot']['host'].append({'mac':'02:00:00:00:00:21','ip':'192.168.1.3','hostname':'','name':'Extender','mws-backhaul':True,'registered':True,'active':True,'link':'up'})
    s=scen('mws_fail');s['show/mws/member']=(500,b'')
    s=scen('mws_empty');s['show/mws/member']=[]
    s=scen('associations_array');s['show/associations']=[]
    s=scen('associations_other_key');s['show/associations']={'stations':[]}
    s=scen('status_object');s['show/associations']={'status':{'status':'error','code':'7405600','message':'busy'}}
    s=scen('mws_unknown');s['show/mws/member']={'list':[{'mac':'02:00:00:00:00:21'}]}
    s=scen('hotspot_fail_controller');s['show/ip/hotspot']=ERROR;s['show/mws/member']=[]
    s=scen('two_values');s['show/associations']=(200,b'{"status":[{"status":"error"}]}\n{}')
    s=scen('status_text');s['show/associations']={'station':[],'status':'error'}
    s=scen('mws_404_body');s['show/mws/member']=(404,b'{"message":"not found"}')
    s=scen('access_point_mode');s['show/ip/hotspot']=(404,b'')
    s=scen('hotspot_map');s['show/ip/hotspot']={'host':{'02:00:00:00:00:21':{'mws-backhaul':True}}}
    s=scen('nowifi_mesh');rc=s['show/rc/interface']
    for k in [k for k in rc if k.startswith('WifiMaster')]: del rc[k]
    s['show/associations']={'station':[]};s['show/mws/member']=[{'mac':'02:00:00:00:00:21'}]
    s=scen('nowifi_hotspot_fail');rc=s['show/rc/interface']
    for k in [k for k in rc if k.startswith('WifiMaster')]: del rc[k]
    s['show/associations']={'station':[]};s['show/ip/hotspot']=ERROR
    s=scen('associations_extra_key');s['show/associations']={'station':None,'stations':[{'mac':'3c:22:fb:10:20:30','ap':'WifiMaster1/AccessPoint0'}]}
    s=scen('backhaul_text');s['show/ip/hotspot']['host'].append({'mac':'02:00:00:00:00:21','mws-backhaul':'yes','registered':True,'active':True})
    s=scen('interface_fail');s['show/interface']=(500,b'')
    s=scen('hotspot_fail');s['show/ip/hotspot']=ERROR
    s=scen('nowifi');rc=s['show/rc/interface']
    for k in [k for k in rc if k.startswith('WifiMaster')]: del rc[k]
    s['show/associations']={'station':[]}
    s=scen('text');s['show/rc/interface']['WifiMaster0/AccessPoint0']['ssid']='Café "5" \\ /'
    s['show/rc/interface']['WifiMaster1/AccessPoint0']['ssid']='Café "5" \\ /'
    s['show/ip/hotspot']['host'][1]['hostname']='TV\\"x'
    s['show/ip/hotspot']['host'][0]['name']='Телефон Ани'
    return out

# --- RCI and webhook ---------------------------------------------------------------------

class Server(http.server.ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self):
        super().__init__(('127.0.0.1',0),Handler)
        self.scenario={};self.requests=[];self.posts=[];self.marks=[];self.answer=(200,b'')
        threading.Thread(target=self.serve_forever,daemon=True).start()
    @property
    def url(self): return 'http://127.0.0.1:%d'%self.server_address[1]

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def reply(self,code,body,ctype='application/json'):
        self.send_response(code);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(body)));self.end_headers()
        self.wfile.write(body)
    def do_GET(self):
        path=self.path.split('?')[0]
        self.server.requests.append(path)
        if path=='/mark': self.server.marks.append(time.monotonic());return self.reply(200,b'')  # see Box.tool
        if not path.startswith('/rci/'): return self.reply(404,b'')
        a=self.server.scenario.get(path[5:],(404,b''))
        if a=='hang': time.sleep(30);return
        if isinstance(a,tuple): return self.reply(*a)
        self.reply(200,json.dumps(a,ensure_ascii=False).encode())
    def do_POST(self):
        body=self.rfile.read(int(self.headers.get('Content-Length',0)))
        self.server.posts.append({'path':self.path,'headers':dict(self.headers),'body':body,'time':time.monotonic()})
        code,text=self.server.answer
        if code=='hang': time.sleep(30);return
        self.reply(code,text,'text/plain; charset=utf-8')

# --- Running the script ------------------------------------------------------------------

def shells():
    """The POSIX shells of this machine to run the script with: busybox ash first (what Entware
    runs), then dash, then sh. A busybox built to prefer its own applets over PATH (busybox-static
    on Debian and Ubuntu) is left out: its logger would bypass the stand-in that records the log."""
    out=[]
    if shutil.which('busybox'):
        r=subprocess.run(['busybox','sh','-c','command -v ls'],capture_output=True,text=True)
        if r.stdout.strip().startswith('/'): out.append(['busybox','sh'])
    if shutil.which('dash'): out.append(['dash'])
    out.append(['sh'])
    return out

class Box:
    """A configuration, a run folder and a bin folder with stand-ins for what an ordinary system
    lacks (flock on macOS; logger writes to a file instead of syslog)."""
    def __init__(self,server,shell=None):
        self.tmp=tempfile.TemporaryDirectory();t=pathlib.Path(self.tmp.name)
        self.server=server;self.shell=shell or shells()[0]
        self.conf=t/'presence-publisher.conf';self.rundir=t/'run';self.bin=t/'bin';self.logfile=t/'log'
        self.bin.mkdir()
        self.tool('logger','echo "$*" >> "%s"\n'%self.logfile)
        if not shutil.which('flock'): self.tool('flock','exit 0\n')
        self.configure()
    def tool(self,name,body):
        """Writes the stand-in bin/<name>, a shell script with this body, and starts it once. macOS
        checks a new program on its first start: 0.2 s, over a second under load, which a run that a
        test times must not spend. That start ends at the first line, so it changes nothing."""
        f=self.bin/name
        f.write_text('#!/bin/sh\n[ -z "$STAND_IN_WARMUP" ] || exit 0\n'+body);f.chmod(0o755)
        subprocess.run([str(f)],env=dict(os.environ,STAND_IN_WARMUP='1'),stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        return f
    def mark_runs(self):
        """A flock that tells the server when it is called: the first step of every run."""
        real=shutil.which('flock')
        self.tool('flock','%s -s -o /dev/null "%s/mark"\n%s\n'%(shutil.which('curl'),self.server.url,'exec %s "$@"'%real if real else 'exit 0'))
    def configure(self,**kw):
        conf={'RCI':self.server.url+'/rci','WEBHOOK_URL':self.server.url+'/api/webhook/'+SECRET,**kw}
        self.conf.write_text(''.join("%s='%s'\n"%kv for kv in conf.items()))
        self.conf.chmod(0o600)
    def env(self):
        return dict(os.environ,PRESENCE_PUBLISHER_CONF=str(self.conf),PRESENCE_PUBLISHER_RUNDIR=str(self.rundir),PRESENCE_PUBLISHER_BIN=str(self.bin),
            PATH=str(self.bin)+':'+os.environ['PATH'])
    def run(self,*args,timeout=60):
        return subprocess.run(self.shell+[str(SCRIPT),*args],capture_output=True,env=self.env(),timeout=timeout)
    def start(self,*args):
        return subprocess.Popen(self.shell+[str(SCRIPT),*args],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=self.env())
    def log(self): return self.logfile.read_text() if self.logfile.exists() else ''
    def close(self): self.tmp.cleanup()

def dump(box,name,s):
    box.server.scenario=copy.deepcopy(s)
    r=box.run('dump')
    assert r.returncode==0,(name,r.stderr.decode(errors='replace'))
    return r.stdout

def main():
    save='--save' in sys.argv
    server=Server();box=Box(server)
    try:
        if save:
            FIXTURES.mkdir(parents=True,exist_ok=True)
            for f in FIXTURES.glob('*.json'): f.unlink()
        for name,s in scenarios().items():
            out=dump(box,name,s)
            print(name,out.decode(errors='replace').rstrip())
            if save: (FIXTURES/(name+'.json')).write_bytes(out)
    finally:
        box.close();server.shutdown()

if __name__=='__main__':
    main()
