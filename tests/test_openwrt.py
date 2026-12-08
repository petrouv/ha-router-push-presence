"""The OpenWrt publisher (openwrt/presence-publisher.sh).

Snapshots captured by openwrt/tests/harness.py from OpenWrt 23.05, 24.10 and 25.12 containers are
fixtures here: each must be accepted by core.Engine and mean what its scenario says. The script
itself runs in an official OpenWrt rootfs container when docker and one of the harness images are
there, and directly inside an OpenWrt rootfs (busybox, jshn, uci, /lib/functions.sh); else those
tests skip."""
import importlib.util,json,os,pathlib,re,shutil,subprocess,sysconfig,tempfile,unittest

root=pathlib.Path(__file__).resolve().parents[1]
def load(name,path): s=importlib.util.spec_from_file_location(name,root/path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
# shellcheck from PATH or from the scripts folder of this Python (requirements-test.txt installs it
# there, which is not on PATH unless the venv is activated). CI sets REQUIRE_SHELLCHECK=1.
REQUIRE_SHELLCHECK=os.environ.get('REQUIRE_SHELLCHECK')=='1'
def shellcheck(): return shutil.which('shellcheck',path=os.pathsep.join([sysconfig.get_path('scripts'),os.environ.get('PATH','')]))
core=load('presence_core','custom_components/router_push_presence/core.py')
FIX=root/'tests/fixtures/openwrt'
SCRIPT=root/'openwrt/presence-publisher.sh'
MAC=re.compile(r'[0-9a-f]{2}(:[0-9a-f]{2}){5}')

def snap(name): return core.parse_payload((FIX/(name+'.json')).read_bytes())
def stations(d): return {(s['mac'],s['interface']) for s in d.get('stations',[])}
def ifaces(d): return {i['id']:i for i in d.get('interfaces',[])}
def hosts(d): return {h['mac']:h for h in d.get('hosts',[])}
HOME=('3c:22:fb:10:20:30','default_radio0');TV=('aa:bb:cc:00:00:05','default_radio1');GUEST=('aa:bb:cc:00:00:03','@wifi-iface[2]')

class Fixtures(unittest.TestCase):
    def test_every_scenario_has_a_fixture_and_each_is_accepted(self):
        names=sorted(p.stem for p in FIX.glob('*.json'))
        self.assertEqual(names,sorted(load('openwrt_harness','openwrt/tests/harness.py').scenarios()))
        for name in names:
            with self.subTest(name):
                body=(FIX/(name+'.json')).read_bytes()
                self.assertIsNone(core.Engine().snapshot('openwrt',body,0.0))
                d=core.parse_payload(body)
                self.assertEqual((d['version'],d['interval'],d['publisher']),(1,15,'openwrt 0.1'))
                for row in d.get('interfaces',[])+d.get('stations',[])+d.get('hosts',[]):
                    self.assertNotIn('',row.values())  # a field without a value is left out
                    self.assertNotIn('vlan',row)
                for s in d.get('stations',[]): self.assertRegex(s['mac'],MAC)
                for h in d.get('hosts',[]): self.assertRegex(h['mac'],MAC)
                self.assertNotIn(b'not-sent-anywhere',body)  # the Wi-Fi keys of the test config

    def test_normal(self):
        d=snap('normal')
        self.assertIs(d['complete'],True)
        self.assertEqual(list(ifaces(d)),['default_radio0','default_radio1','@wifi-iface[2]'])  # not the client link
        self.assertEqual(ifaces(d)['default_radio0'],{'id':'default_radio0','ssid':'Home','name':'radio0 (2.4 GHz)','bridge':'br-lan'})
        self.assertEqual(ifaces(d)['@wifi-iface[2]']['bridge'],'br-guest')
        self.assertEqual(stations(d),{HOME,TV,GUEST})  # aa:bb:cc:00:00:02 is only 'auth', not 'authorized'
        h=hosts(d)
        self.assertEqual(h['3c:22:fb:10:20:30'],{'mac':'3c:22:fb:10:20:30','ip':'192.168.1.23','label':'Anna-phone'})
        self.assertEqual(h['aa:bb:cc:00:00:02'],{'mac':'aa:bb:cc:00:00:02','ip':'192.168.1.24'})  # '*' is no host name
        self.assertEqual(h['aa:bb:cc:00:00:05'],{'mac':'aa:bb:cc:00:00:05','ip':'192.168.1.26','hostname':'tv'})
        self.assertEqual(h['aa:bb:cc:00:00:04'],{'mac':'aa:bb:cc:00:00:04','label':'Dock'})  # static, no lease
        self.assertEqual(h['aa:bb:cc:00:00:09'],{'mac':'aa:bb:cc:00:00:09','label':'Printer'})
        self.assertEqual(len(h),6)  # no IPv6 lease line, no disabled static host

    def test_switched_off_by_the_owner(self):
        d=snap('disabled');i=ifaces(d)
        self.assertIs(d['complete'],True)
        self.assertIs(i['default_radio0']['enabled'],False)  # its radio is disabled
        self.assertIs(i['default_radio1']['enabled'],False)  # netifd leaves it out; uci still has it
        self.assertNotIn('enabled',i['@wifi-iface[2]'])
        self.assertEqual(stations(d),{GUEST})

    def test_radio_down_and_dfs_are_not_running_but_complete(self):
        for name in ['down','dfs']:
            with self.subTest(name):
                d=snap(name);i=ifaces(d)
                self.assertIs(d['complete'],True)
                self.assertIs(i['default_radio1']['running'],False)
                self.assertIs(i['@wifi-iface[2]']['running'],False)
                self.assertNotIn('running',i['default_radio0'])
                self.assertEqual(stations(d),{HOME})

    def test_failed_reads_are_incomplete_never_not_running(self):
        d=snap('clients_fail')
        self.assertIs(d['complete'],False);self.assertEqual(stations(d),{TV,GUEST})
        self.assertNotIn('running',ifaces(d)['default_radio0'])
        d=snap('status_fail')
        self.assertIs(d['complete'],False);self.assertNotIn('running',ifaces(d)['default_radio1'])
        d=snap('wireless_fail')
        self.assertIs(d['complete'],False);self.assertEqual(d['stations'],[])
        self.assertEqual(len(d['interfaces']),3)
        for i in d['interfaces']: self.assertNotIn('running',i)
        self.assertIn('hosts',d)

    def test_station_on_an_unlisted_access_point(self):
        d=snap('unlisted')
        self.assertIs(d['complete'],False)
        self.assertNotIn('hidden',ifaces(d))
        self.assertNotIn('aa:bb:cc:00:00:07',{m for m,_ in stations(d)})
        self.assertIs(snap('foreign_idle')['complete'],True)  # nobody authorized on it

    def test_unreadable_list_of_hostapd_objects_is_incomplete(self):
        d=snap('list_fail')
        self.assertIs(d['complete'],False);self.assertEqual(stations(d),{HOME,TV,GUEST})

    def test_access_points_without_any_hostapd_object_are_incomplete(self):
        # A vendor driver: netifd set the access points up, but there is no station list to read,
        # and nothing shows that they cannot serve clients.
        d=snap('no_hostapd')
        self.assertIs(d['complete'],False);self.assertEqual(stations(d),set())
        for i in d['interfaces']: self.assertNotIn('running',i)
        self.assertIs(snap('dfs')['complete'],True)  # one BSS without an object, others with one

    def test_wired_8021x_port_is_not_an_access_point(self):
        d=snap('wired')
        self.assertIs(d['complete'],True)  # its authorized client is wired
        self.assertEqual(stations(d),{HOME,TV,GUEST})

    def test_one_section_on_two_radios(self):
        d=snap('multiradio');i=ifaces(d)
        self.assertEqual((i['iot/radio0']['name'],i['iot/radio1']['name']),('radio0 (2.4 GHz)','radio1 (5 GHz)'))
        self.assertIn(('aa:bb:cc:00:00:0b','iot/radio0'),stations(d))

    def test_text(self):
        body=(FIX/'text.json').read_bytes()
        self.assertIn(b'"Caf\xe9 \\"5\\" \\\\ \\/"',body)  # SSID bytes as they are, JSON escapes
        d=core.parse_payload(body)
        self.assertEqual(ifaces(d)['default_radio0']['ssid'],'Caf� "5" \\ /')
        self.assertEqual(hosts(d)['aa:bb:cc:00:00:05']['hostname'],'TV\\"x')

    def test_odhcpd(self):
        h=hosts(snap('odhcpd'))
        self.assertEqual(h['3c:22:fb:10:20:30'],{'mac':'3c:22:fb:10:20:30','ip':'192.168.1.23','label':'Anna-phone'})
        self.assertEqual(h['aa:bb:cc:00:00:02'],{'mac':'aa:bb:cc:00:00:02','ip':'192.168.1.24'})
        self.assertEqual(h['aa:bb:cc:00:00:05']['hostname'],'tv')

    def test_without_wifi_or_hosts(self):
        d=snap('nowifi')
        self.assertEqual(set(d),{'version','interval','publisher','hosts'})
        self.assertNotIn('hosts',snap('nohosts'))

class Script(unittest.TestCase):
    def test_syntax(self):
        sh=shutil.which('busybox')
        cmd=[sh,'sh','-n'] if sh else ['sh','-n']
        for f in ['presence-publisher.sh','presence-publisher.init','tests/ubus-stub.sh']:
            r=subprocess.run(cmd+[str(root/'openwrt'/f)],capture_output=True,text=True)
            self.assertEqual(r.returncode,0,r.stderr)

    def test_shellcheck(self):
        sc=shellcheck()
        if not sc:
            if REQUIRE_SHELLCHECK: self.fail('REQUIRE_SHELLCHECK=1, but shellcheck is not installed')
            self.skipTest('shellcheck not installed')
        r=subprocess.run([sc,'-s','busybox',str(SCRIPT),str(root/'openwrt/presence-publisher.init'),str(root/'openwrt/tests/ubus-stub.sh')],capture_output=True,text=True)
        if r.returncode and 'busybox' in r.stderr and not REQUIRE_SHELLCHECK: self.skipTest('this shellcheck has no busybox dialect (before 0.10)')
        self.assertEqual(r.returncode,0,(r.stdout+r.stderr)[-2000:])

    def test_example_config_and_secrets(self):
        text=SCRIPT.read_text()
        self.assertNotIn('set -x',text)
        self.assertNotRegex(text,r'\b(log|die|report)\b[^\n]*\$\{?(URL|PASSWORD)\b')  # never logged or printed
        conf=(root/'openwrt/presence_publisher.config').read_text()
        self.assertIn("config publisher 'main'",conf);self.assertIn('chmod 600',conf)
        # mosquitto_pub: QoS 1, never retained, no persistent session; credentials only in its
        # options file (harness.py --mqtt checks all of it against a broker).
        call=re.search(r'limited "\$SEND_TIMEOUT" mosquitto_pub ([^\n]*\\\n[^\n]*)',text).group(1)
        self.assertIn('-q 1',call);self.assertIn('-t "$BASE_TOPIC/sources/$SOURCE"',call)
        self.assertNotRegex(call,r'(^|\s)(-r|--retain|-c|--disable-clean-session|-P|--pw|-u|-h|-L)\b')
        self.assertIn('echo "-P $PASSWORD"',text)

    @unittest.skipUnless(all(map(shutil.which,['busybox','jshn','uci'])) and os.path.exists('/lib/functions.sh'),'needs busybox, jshn, uci and /lib/functions.sh (OpenWrt)')
    def test_dump_runs_like_in_the_containers(self):
        harness=load('openwrt_harness','openwrt/tests/harness.py')
        s=harness.scenarios()['normal']
        with tempfile.TemporaryDirectory() as tmp:
            t=pathlib.Path(tmp);conf=t/'config';stub=t/'stub';conf.mkdir();stub.mkdir()
            w=harness.WIRELESS
            for k,v in s['wireless'].items(): w=w.replace('{%s}'%k,v)
            (conf/'wireless').write_text(w)
            (conf/'dhcp').write_text(harness.DHCP.format(**s['dhcp']).replace('/tmp/dhcp.leases',str(t/'leases')))
            (t/'leases').write_text(s['leases'])
            (conf/'presence_publisher').write_text("config publisher 'main'\n\toption transport 'webhook'\n")
            env=dict(os.environ,UCI_CONFIG_DIR=str(conf),UBUS_STUB=str(stub),PATH=str(t)+':'+os.environ['PATH'])
            show=subprocess.run(['uci','-c',str(conf),'show','wireless'],capture_output=True,text=True,env=env).stdout
            anon=[l.split('.')[1].split('=')[0] for l in show.splitlines() if l.endswith('=wifi-iface')][2]
            for k,v in s['ubus'].items():
                (stub/(k if k.endswith('.rc') else k+'.json')).write_text(str(v) if k.endswith('.rc') else json.dumps(v).replace('{anon}',anon))
            (stub/'list.txt').write_text(''.join(l+'\n' for l in s['list']))
            ubus=t/'ubus';ubus.write_bytes((root/'openwrt/tests/ubus-stub.sh').read_bytes());ubus.chmod(0o755)
            r=subprocess.run(['busybox','sh',str(SCRIPT),'dump'],capture_output=True,env=env)
            self.assertEqual(r.returncode,0,r.stderr)
            got=core.parse_payload(r.stdout);want=snap('normal')
            for i in got.get('interfaces',[])+want['interfaces']: i.pop('bridge',None)  # no such devices here
            self.assertEqual(got,want)

def docker_tag():
    """The newest harness image docker has, or None (no docker, daemon down, no image)."""
    if not shutil.which('docker'): return None
    harness=load('openwrt_harness','openwrt/tests/harness.py')
    for tag in reversed(harness.TAGS):
        try: r=subprocess.run(['docker','image','inspect','openwrt/rootfs:aarch64_generic-'+tag],capture_output=True,timeout=30)
        except subprocess.TimeoutExpired: return None
        if r.returncode==0: return tag
    return None

class Container(unittest.TestCase):
    """The script in an official rootfs container must still produce every fixture byte for byte,
    so a change to the script cannot pass while the fixtures go stale."""
    @classmethod
    def setUpClass(cls):
        cls.tag=docker_tag()
        if not cls.tag: raise unittest.SkipTest('needs docker and an image openwrt/rootfs:aarch64_generic-<tag> (openwrt/tests/harness.py)')

    def test_dump_reproduces_every_fixture(self):
        harness=load('openwrt_harness','openwrt/tests/harness.py')
        name='test-openwrt-%d'%os.getpid()
        try:
            harness.start(self.tag,name)
            for scen,s in harness.scenarios().items():
                with self.subTest(scen):
                    harness.configure(name,self.tag,s,'http://127.0.0.1:9/not-sent')
                    got=harness.sh(name,'presence-publisher dump').stdout
                    self.assertEqual(got.rstrip(b'\n'),(FIX/(scen+'.json')).read_bytes().rstrip(b'\n'))
        finally:
            subprocess.run(['docker','rm','-f',name],capture_output=True)

if __name__=='__main__':
    unittest.main()
