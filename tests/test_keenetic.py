"""The Keenetic publisher (keenetic/presence-publisher.sh), EXPERIMENTAL.

Snapshots written by keenetic/tests/rci_stub.py --save are fixtures here: each must be accepted by
core.Engine and mean what its scenario says. The stand-in RCI answers are modelled on public
dumps, not captured on a Keenetic. When curl and jq are installed the script itself runs here
against that stand-in (with busybox ash, dash or sh, whichever is found first): it must reproduce
every fixture, send by webhook and keep the webhook address and the Wi-Fi keys out of everything
it prints or logs."""
import importlib.util,os,pathlib,re,shutil,signal,subprocess,sysconfig,time,unittest

root=pathlib.Path(__file__).resolve().parents[1]
def load(name,path): s=importlib.util.spec_from_file_location(name,root/path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
# shellcheck from PATH or from the scripts folder of this Python (requirements-test.txt installs it
# there, which is not on PATH unless the venv is activated). CI sets REQUIRE_SHELLCHECK=1.
REQUIRE_SHELLCHECK=os.environ.get('REQUIRE_SHELLCHECK')=='1'
def shellcheck(): return shutil.which('shellcheck',path=os.pathsep.join([sysconfig.get_path('scripts'),os.environ.get('PATH','')]))
core=load('presence_core','custom_components/router_push_presence/core.py')
stub=load('keenetic_rci_stub','keenetic/tests/rci_stub.py')
FIX=root/'tests/fixtures/keenetic'
SCRIPT=root/'keenetic/presence-publisher.sh'
MAC=re.compile(r'[0-9a-f]{2}(:[0-9a-f]{2}){5}')

def snap(name): return core.parse_payload((FIX/(name+'.json')).read_bytes())
def stations(d): return {(s['mac'],s['interface']) for s in d.get('stations',[])}
def ifaces(d): return {i['id']:i for i in d.get('interfaces',[])}
def hosts(d): return {h['mac']:h for h in d.get('hosts',[])}
A0,A1,A2,B0='WifiMaster0/AccessPoint0','WifiMaster0/AccessPoint1','WifiMaster0/AccessPoint2','WifiMaster1/AccessPoint0'
HOME=('3c:22:fb:10:20:30',B0);TV=('aa:bb:cc:00:00:05',A0);GUEST=('aa:bb:cc:00:00:03',A1)

class Fixtures(unittest.TestCase):
    def test_every_scenario_has_a_fixture_and_each_is_accepted(self):
        names=sorted(p.stem for p in FIX.glob('*.json'))
        self.assertEqual(names,sorted(stub.scenarios()))
        for name in names:
            with self.subTest(name):
                body=(FIX/(name+'.json')).read_bytes()
                self.assertIsNone(core.Engine().snapshot('keenetic',body,0.0))
                d=core.parse_payload(body)
                self.assertEqual((d['version'],d['interval'],d['publisher']),(1,15,'keenetic 0.1'))
                for row in d.get('interfaces',[])+d.get('stations',[])+d.get('hosts',[]):
                    self.assertNotIn('',row.values())
                    self.assertNotIn('running',row)  # RCI's link state is not the protocol's running
                for s in d.get('stations',[]): self.assertRegex(s['mac'],MAC)
                for h in d.get('hosts',[]): self.assertRegex(h['mac'],MAC)
                self.assertNotIn(stub.PSK.encode(),body)

    def test_normal(self):
        d=snap('normal');i=ifaces(d)
        self.assertIs(d['complete'],True)
        self.assertEqual(list(i),[A0,A1,A2,B0])  # not the client link WifiStation0
        self.assertEqual(i[A0],{'id':A0,'ssid':'Home','name':'AccessPoint0 (2.4 GHz)','bridge':'Bridge0'})
        self.assertEqual(i[B0],{'id':B0,'ssid':'Home','name':'Kitchen (5 GHz)'})  # its description; not in a bridge
        self.assertIs(i[A2]['enabled'],False)  # no "up": switched off
        self.assertEqual(stations(d),{HOME,TV,GUEST})  # aa:bb:cc:00:00:02 is not authenticated yet
        h=hosts(d)
        self.assertEqual(h['3c:22:fb:10:20:30'],{'mac':'3c:22:fb:10:20:30','ip':'192.168.1.23','hostname':'iPhone','label':'Anna-phone'})
        self.assertEqual(h['aa:bb:cc:00:00:02'],{'mac':'aa:bb:cc:00:00:02','ip':'192.168.1.24'})
        self.assertEqual(h['aa:bb:cc:00:00:04'],{'mac':'aa:bb:cc:00:00:04','label':'Printer'})  # offline: no 0.0.0.0
        self.assertEqual(h['aa:bb:cc:00:00:06'],{'mac':'aa:bb:cc:00:00:06','hostname':'laptop'})  # the name only repeats it
        self.assertEqual(h['aa:bb:cc:00:00:08']['ip'],'192.168.1.28')  # AA-BB-.. read as aa:bb:..
        self.assertNotIn('aa:bb:cc:00:00:07',h)  # neither registered nor active
        self.assertEqual(len(h),6)

    def test_one_station_as_an_object(self):
        d=snap('one_station')
        self.assertIs(d['complete'],True);self.assertEqual(stations(d),{HOME})

    def test_no_stations(self):
        d=snap('empty')
        self.assertIs(d['complete'],True);self.assertEqual(d['stations'],[])

    def test_authenticated_as_text(self):
        d=snap('auth_text')
        self.assertIs(d['complete'],True)
        self.assertEqual(stations(d),{HOME,TV,GUEST})  # "yes", none, "1"; "no" is left out

    def test_switched_off_access_point_and_radio(self):
        d=snap('switched_off');i=ifaces(d)
        self.assertIs(d['complete'],True)
        self.assertIs(i[A1]['enabled'],False);self.assertIs(i[B0]['enabled'],False)  # B0: its radio is off
        self.assertNotIn('enabled',i[A0])

    def test_failed_reads_are_incomplete(self):
        for name in ['rc_fail','associations_fail','associations_error','associations_404','malformed','mws_fail',
                'associations_array','associations_other_key','status_object','two_values','status_text','associations_extra_key']:
            with self.subTest(name):
                d=snap(name)
                self.assertIs(d['complete'],False)
                self.assertTrue(d['hosts'])  # hosts are still sent
        self.assertEqual(snap('rc_fail')['interfaces'],[])
        for name in ['associations_fail','associations_error','associations_404','malformed','associations_array','associations_other_key','status_object','two_values','status_text','associations_extra_key']:
            self.assertEqual(snap(name)['stations'],[])

    def test_doubtful_stations_are_incomplete(self):
        for name in ['unknown_ap','no_ssid','bad_station']:
            with self.subTest(name):
                d=snap(name)
                self.assertIs(d['complete'],False)
                self.assertLessEqual({HOME,TV},stations(d))
        self.assertNotIn(A1,ifaces(snap('no_ssid')))

    def test_wifi_system_is_incomplete(self):
        for name in ['mesh','mesh_backhaul','mws_unknown','hotspot_map','nowifi_mesh','nowifi_hotspot_fail','backhaul_text']:
            with self.subTest(name): self.assertIs(snap(name)['complete'],False)
        self.assertEqual(snap('nowifi_mesh')['interfaces'],[]);self.assertEqual(snap('nowifi_hotspot_fail')['interfaces'],[])  # not left out: that would read as no Wi-Fi
        for name in ['mws_empty','mws_404_body','access_point_mode']:  # 404 is no member list, whatever its body
            with self.subTest(name): self.assertIs(snap(name)['complete'],True)
        self.assertNotIn('hosts',snap('access_point_mode'))

    def test_side_reads(self):
        d=snap('interface_fail')  # bridges only
        self.assertIs(d['complete'],True);self.assertNotIn('bridge',ifaces(d)[A0])
        # Without a member list (404) the hosts are the only sign of extenders.
        d=snap('hotspot_fail')
        self.assertIs(d['complete'],False);self.assertNotIn('hosts',d)
        d=snap('hotspot_fail_controller')
        self.assertIs(d['complete'],True);self.assertNotIn('hosts',d)

    def test_without_wifi(self):
        d=snap('nowifi')
        self.assertNotIn('complete',d);self.assertNotIn('interfaces',d);self.assertTrue(d['hosts'])

    def test_text(self):
        d=snap('text')
        self.assertEqual(ifaces(d)[A0]['ssid'],'Café "5" \\ /')
        self.assertEqual(hosts(d)['aa:bb:cc:00:00:05']['hostname'],'TV\\"x')
        self.assertEqual(hosts(d)['3c:22:fb:10:20:30']['label'],'Телефон Ани')

class Script(unittest.TestCase):
    def test_syntax(self):
        for shell in stub.shells():
            for f in ['presence-publisher.sh','S99presence-publisher','presence-publisher.conf']:
                with self.subTest(shell=shell[0],file=f):
                    r=subprocess.run(shell+['-n',str(root/'keenetic'/f)],capture_output=True,text=True)
                    self.assertEqual(r.returncode,0,r.stderr)

    def test_shellcheck(self):
        sc=shellcheck()
        if not sc:
            if REQUIRE_SHELLCHECK: self.fail('REQUIRE_SHELLCHECK=1, but shellcheck is not installed')
            self.skipTest('shellcheck not installed')
        r=subprocess.run([sc,'-s','busybox',str(SCRIPT),str(root/'keenetic/S99presence-publisher'),str(root/'keenetic/tests/entware.sh')],capture_output=True,text=True)
        if r.returncode and 'busybox' in r.stderr and not REQUIRE_SHELLCHECK: self.skipTest('this shellcheck has no busybox dialect (before 0.10)')
        self.assertEqual(r.returncode,0,(r.stdout+r.stderr)[-2000:])

    def test_secrets_and_regular_expressions(self):
        text=SCRIPT.read_text()
        self.assertNotIn('set -x',text)
        self.assertNotRegex(text,r'\b(log|die|report)\b[^\n]*\$\{?(WEBHOOK_URL|PASSWORD)\b')
        self.assertNotRegex(text,r'curl[^\n]*\$\{?WEBHOOK_URL')  # the address goes in a file
        self.assertIn('-K "$RUNDIR/curl.conf"',text)
        # jq of Entware is built without oniguruma.
        build=text.split("BUILD='",1)[1].split("\n'\n",1)[0]
        self.assertNotRegex(build,r'\b(test|match|capture|scan|splits|sub|gsub)\s*\(')
        # the Wi-Fi key fields of show rc interface are never read
        self.assertNotRegex(build,r'\b(psk|authentication|security-level)\b')
        call=re.search(r'limited "\$SEND_TIMEOUT" mosquitto_pub ([^\n]*\\\n[^\n]*)',text).group(1)
        self.assertIn('-q 1',call);self.assertNotRegex(call,r'(^|\s)(-r|--retain|-c|-P|-u|-h)\b')
        conf=(root/'keenetic/presence-publisher.conf').read_text()
        self.assertIn('chmod 600',conf)

@unittest.skipUnless(os.environ.get('KEENETIC_ENTWARE'),'only in keenetic/tests/entware.sh')
class Entware(unittest.TestCase):
    def test_the_tools_are_entwares(self):
        # The script must run under Entware's busybox ash, with Entware's jq (no oniguruma),
        # curl and flock, not with tools of the host system.
        self.assertEqual(stub.shells()[0],['busybox','sh'])
        for tool in ['busybox','jq','curl','flock','logger']:
            with self.subTest(tool):
                self.assertTrue(os.path.realpath(shutil.which(tool)).startswith('/opt/'),shutil.which(tool))
        r=subprocess.run(['jq','-n','"a" | test("a")'],capture_output=True,text=True)
        self.assertNotEqual(r.returncode,0,'this jq has regular expressions: not the Entware build')

    def test_service_script(self):
        # Installed as docs/keenetic.md says, started, checked and stopped by the Entware service script.
        server=stub.Server();server.scenario=stub.scenarios()['normal']
        init=pathlib.Path('/opt/etc/init.d/S99presence-publisher')
        try:
            init.parent.mkdir(parents=True,exist_ok=True)
            for src,dst,mode in [(SCRIPT,'/opt/bin/presence-publisher',0o755),(root/'keenetic/S99presence-publisher',str(init),0o755)]:
                pathlib.Path(dst).write_bytes(src.read_bytes());os.chmod(dst,mode)
            conf=pathlib.Path('/opt/etc/presence-publisher.conf')
            conf.write_text("RCI='%s/rci'\nWEBHOOK_URL='%s/api/webhook/%s'\nINTERVAL='5'\n"%(server.url,server.url,stub.SECRET));conf.chmod(0o600)
            sh=lambda *a: subprocess.run([str(init),*a],capture_output=True,text=True,timeout=30)
            self.assertEqual(sh('start').returncode,0)
            self.assertIn('already running',sh('start').stdout)
            self.assertEqual(sh('check').stdout.strip(),'alive')
            deadline=time.monotonic()+8
            while not server.posts and time.monotonic()<deadline: time.sleep(0.1)
            self.assertTrue(server.posts)
            pid=int(pathlib.Path('/opt/var/run/presence-publisher.pid').read_text())
            t=time.monotonic();self.assertEqual(sh('stop').returncode,0);self.assertLess(time.monotonic()-t,3)
            self.assertFalse(os.path.exists('/proc/%d'%pid))
            r=sh('check');self.assertEqual((r.returncode,r.stdout.strip()),(1,'dead'))
            self.assertFalse(os.path.exists('/opt/var/run/presence-publisher.pid'))
            self.assertFalse(os.path.exists('/tmp/presence-publisher/curl.conf'))  # the address goes with the service
        finally:
            subprocess.run([str(init),'stop'],capture_output=True)
            server.shutdown();server.server_close()

needs=unittest.skipUnless(shutil.which('curl') and shutil.which('jq'),'needs curl and jq')

@needs
class Live(unittest.TestCase):
    def setUp(self):
        self.server=stub.Server();self.box=stub.Box(self.server)
        self.server.scenario=stub.scenarios()['normal']
    def tearDown(self):
        self.box.close();self.server.shutdown();self.server.server_close()
    def clean(self,*texts):
        for t in texts+(self.box.log(),):
            if isinstance(t,bytes): t=t.decode(errors='replace')
            self.assertNotIn(stub.SECRET,t);self.assertNotIn(stub.PSK,t)

    def test_dump_reproduces_every_fixture(self):
        for name,s in stub.scenarios().items():
            with self.subTest(name):
                self.assertEqual(stub.dump(self.box,name,s),(FIX/(name+'.json')).read_bytes())

    def test_other_shells(self):
        for shell in stub.shells()[1:]:
            with self.subTest(shell[0]):
                box=stub.Box(self.server,shell)
                try: self.assertEqual(stub.dump(box,'normal',stub.scenarios()['normal']),(FIX/'normal.json').read_bytes())
                finally: box.close()

    def test_once_sends_and_logs_changes_only(self):
        r=self.box.run('once');self.assertEqual(r.returncode,0,r.stderr)
        post=self.server.posts[-1]
        self.assertEqual(post['path'],'/api/webhook/'+stub.SECRET)
        self.assertEqual(post['headers']['Content-Type'],'application/json')
        self.assertEqual(post['body'],(FIX/'normal.json').read_bytes().rstrip(b'\n')+b'\n')
        self.box.run('once')
        self.assertEqual(self.box.log().count('snapshots are accepted'),1)
        # The body of an error answer is never logged: it may repeat the address.
        for body in [b'Snapshot rejected: version',b'rejected '+stub.SECRET[:8].encode()+b'\n'+stub.SECRET[8:].encode()]:
            self.server.answer=(400,body);r=self.box.run('once');self.assertEqual(r.returncode,1)
            self.assertTrue(self.box.log().rstrip().endswith('webhook: HTTP error 400'),self.box.log()[-200:])
            self.server.answer=(500,b'');self.box.run('once')
        self.assertNotIn(stub.SECRET[:8].lower(),self.box.log().lower())
        self.assertNotIn('rejected',self.box.log())
        self.clean(r.stdout,r.stderr)
        self.assertEqual(sorted(os.listdir(self.box.rundir)),['curl.conf','last','lock','snapshot.json'])  # no RCI answers left
        self.assertEqual(os.stat(self.box.rundir).st_mode&0o777,0o700)

    def test_no_http_status(self):
        # curl exits with 0 but gives no status when it cannot write the code (a full /tmp: curl 8.23
        # of Entware exits with 0 writing it to /dev/full) or got no HTTP answer (000). No server
        # can cause it: on a status line without a code from 100 to 999 curl exits with 1 or 52. So
        # a curl stand-in answers the send; the RCI requests go to the real curl.
        real=shutil.which('curl')
        for code in ['000','']:
            with self.subTest(code=code):
                self.box.tool('curl','case " $* " in *" -K "*) printf %%s "%s"; exit 0 ;; esac\nexec %s "$@"\n'%(code,real))
                r=self.box.run('once');self.assertEqual(r.returncode,1)
                self.assertEqual((self.box.rundir/'last').read_text(),'webhook: no HTTP status received\n')
                self.clean(r.stdout,r.stderr)
        self.assertIn('webhook: no HTTP status received',self.box.log());self.assertNotIn('HTTP error',self.box.log())
        self.assertEqual(self.server.posts,[])

    # A run folder that cannot be written (a full /tmp). entware.sh runs as root, which permissions
    # do not stop: a directory stands in for a file that cannot be created, and a curl stand-in for
    # the RCI requests exits with 23, as curl does when it cannot write an answer (checked with
    # Entware's curl 8.23 on /dev/full, a missing folder and a directory), leaving part of it.
    def full_rci(self):
        flag=pathlib.Path(self.box.tmp.name)/'full';calls=pathlib.Path(self.box.tmp.name)/'calls'
        self.box.tool('curl','case " $* " in *" -K "*) ;; *) if [ -e "%s" ]; then echo x >> "%s"\n'
            'for a; do [ "$o" = -o ] && printf \'{"psk": "%s\' > "$a"; o=$a; done; exit 23; fi ;; esac\nexec %s "$@"\n'
            %(flag,calls,stub.PSK,shutil.which('curl')))
        flag.touch();return flag,calls
    # write_file writes under a name with the process id, which a test cannot know, and renames it;
    # a directory at the final name does not stop mv (it moves the file into it). So a stand-in for
    # mv fails the rename into each of these names once, in this order.
    def failing_mv(self,*names):
        q=pathlib.Path(self.box.tmp.name)/'renames';q.write_text(''.join(n+'\n' for n in names))
        self.box.tool('mv','for a; do t=${a##*/}; done\nif [ "$(head -n 1 "%(q)s")" = "$t" ]; then\n'
            'tail -n +2 "%(q)s" > "%(q)s.n"; %(mv)s -f "%(q)s.n" "%(q)s"; exit 1; fi\nexec %(mv)s "$@"\n'%{'q':q,'mv':shutil.which('mv')})
        return q
    # On a full /tmp it is the write that fails (cat), after writing part of the file. The shell
    # creates the file under the name with the process id before cat starts, so a stand-in for cat
    # without arguments knows the file by it: it writes part of its input and fails once for each
    # of these names, in this order.
    def failing_cat(self,*names):
        q=pathlib.Path(self.box.tmp.name)/'writes';q.write_text(''.join(n+'\n' for n in names))
        self.box.tool('cat','if [ $# = 0 ]; then for f in "%(d)s/$(head -n 1 "%(q)s")".[0-9]*; do [ -e "$f" ] || continue\n'
            'tail -n +2 "%(q)s" > "%(q)s.n"; %(mv)s -f "%(q)s.n" "%(q)s"; head -c 10; exit 1; done; fi\nexec %(cat)s "$@"\n'
            %{'d':self.box.rundir,'q':q,'mv':shutil.which('mv'),'cat':shutil.which('cat')})
        return q
    # A run that fails at the lock leaves no trace a test could wait for. The service loop calls
    # sleep after each run and starts the next one when it ends, so a stand-in for sleep runs one of
    # these shell commands in $RUNDIR at each call, in this order. A send calls sleep for its time
    # limit too, in a subshell that may be ended before that call: the commands must run out before
    # the first send.
    def after_runs(self,*steps):
        q=pathlib.Path(self.box.tmp.name)/'steps';q.write_text(''.join(s+'\n' for s in steps))
        self.box.tool('sleep','s=$(head -n 1 "%(q)s"); tail -n +2 "%(q)s" > "%(q)s.n"; %(mv)s -f "%(q)s.n" "%(q)s"\n'
            '(cd "%(d)s" && eval "$s")\nexec %(sleep)s "$@"\n'%{'q':q,'d':self.box.rundir,'mv':shutil.which('mv'),'sleep':shutil.which('sleep')})
        return q
    def lines(self): return [l.split(' -- ',1)[1] for l in self.box.log().splitlines()]

    def test_full_run_folder_once(self):
        full='%s cannot be written'%self.box.rundir
        pubs=pathlib.Path(self.box.tmp.name)/'pubs'
        def sent(): return len(self.server.posts)+(len(pubs.read_text().splitlines()) if pubs.exists() else 0)
        def works(line):
            n=sent();self.assertEqual(self.box.run('once').returncode,0)
            self.assertEqual(self.lines()[-1],line);self.assertEqual(sent(),n+1)
        def fails(new):  # a run that sends nothing, leaves nothing behind and logs a line only when the result changed
            n,m=len(self.lines()),sent();r=self.box.run('once')
            self.assertEqual(r.returncode,1,r.stderr);self.clean(r.stdout,r.stderr)
            self.assertEqual(self.lines()[n:],[full] if new else [])
            self.assertEqual(sent(),m)
            self.assertEqual((self.box.rundir/'last').read_text(),full+'\n')
            self.assertFalse((self.box.rundir/'rci').exists())  # nor what it got of an answer
            self.assertEqual([f for f in os.listdir(self.box.rundir) if re.search(r'\.[0-9]+$',f)],[])
        works('webhook: snapshots are accepted')
        (self.box.rundir/'lock').unlink();(self.box.rundir/'lock').mkdir()
        fails(True)
        self.assertIn('-p daemon.err -- '+full,self.box.log())  # an error: nothing was sent
        (self.box.rundir/'lock').rmdir()
        flag,calls=self.full_rci()
        fails(False)  # another file, the same result
        self.assertTrue(calls.exists())
        r=self.box.run('dump')
        self.assertEqual((r.returncode,r.stdout),(1,b''));self.assertIn(full.encode(),r.stderr)
        flag.unlink();(self.box.rundir/'code').mkdir()
        fails(False)
        (self.box.rundir/'code').rmdir()
        works('webhook: snapshots are accepted')
        self.assertEqual(sorted(os.listdir(self.box.rundir)),['curl.conf','last','lock','snapshot.json'])
        # A read that fails leaves null in place of its answer. show mws member answers 404 on a
        # router that is not a Wi-Fi System controller, so its null is the first file a nearly full
        # /tmp refuses (seen on a tmpfs with four pages free). A directory at that name refuses it.
        curl=self.box.bin/'curl'  # a stand-in for each path, removed after it
        for path in ['show/interface','show/rc/interface','show/associations','show/mws/member','show/ip/hotspot']:
            with self.subTest(path):
                self.box.tool('curl','case " $* " in *"/rci/%s "*) for a; do [ "$o" = -o ] && mkdir "$a"; o=$a; done; printf 404; exit 0 ;; esac\n'
                    'exec %s "$@"\n'%(path,shutil.which('curl')))
                fails(True)
                curl.unlink()
                works('webhook: snapshots are accepted')
        for name in ['snapshot.json','curl.conf']:
            for failing in [self.failing_cat,self.failing_mv]:
                with self.subTest(name,by=failing.__name__):
                    q=failing(name);fails(True);self.assertEqual(q.read_text(),'')  # failed at that file
                    works('webhook: snapshots are accepted')
        # The file for mosquitto_pub's messages and its options file, with a stand-in that publishes.
        self.box.tool('mosquitto_pub','echo x >> "%s"\n'%pubs)
        self.box.configure(TRANSPORT='mqtt',SOURCE='keenetic',BASE_TOPIC='presence',BROKER='127.0.0.1')
        (self.box.rundir/'error').mkdir()
        fails(True)
        (self.box.rundir/'error').rmdir()
        works('mqtt: snapshots are published')
        for failing in [self.failing_cat,self.failing_mv]:
            with self.subTest('mosquitto_pub',by=failing.__name__):
                q=failing('mosquitto_pub');fails(True);self.assertEqual(q.read_text(),'')
                works('mqtt: snapshots are published')
        self.clean()

    def test_full_run_folder_loop(self):
        # $RUNDIR/last cannot be kept either (a directory), so a failed run after a failed run stays
        # silent only if the loop passes FULL on, which it must for every run that ends with 3.
        # Runs 1 to 6 fail at the lock, the code file, the RCI answers, snapshot.json, curl.conf and
        # the lock: one line, as each but the first follows a run that ended with 3. Run 7 sends
        # (HTTP 500) and cannot keep its result either; run 8 fails at the lock again and logs only
        # if the loop forgot FULL after run 7, which ended with 1.
        full='%s cannot be written'%self.box.rundir
        self.box.configure(INTERVAL='5');self.server.answer=(500,b'')
        self.box.rundir.mkdir(mode=0o700);(self.box.rundir/'last').mkdir();(self.box.rundir/'lock').mkdir()
        flag,calls=self.full_rci();flag.unlink()
        renames=self.failing_mv()  # filled after run 3: run 2 renames these files too
        steps=self.after_runs('rmdir lock && mkdir code','rmdir code && touch "%s"'%flag,
            'rm "%s" && printf "%%s\\n" snapshot.json curl.conf > "%s"'%(flag,renames),':','rm lock && mkdir lock','rmdir lock')
        p=self.box.start('run')
        try:
            deadline=time.monotonic()+40
            while not self.server.posts and time.monotonic()<deadline: time.sleep(0.1)
            self.assertEqual(len(self.server.posts),1)
            # Run 7 holds the lock file it created: replaced for run 8, unlike the code file, which
            # run 7 still reads.
            (self.box.rundir/'lock').unlink();(self.box.rundir/'lock').mkdir()
            deadline=time.monotonic()+8
            while len(self.lines())<4 and time.monotonic()<deadline: time.sleep(0.1)
            self.assertEqual(self.lines(),['started: webhook every 5 seconds',full,'webhook: HTTP error 500',full])
        finally:
            p.send_signal(signal.SIGTERM)
            self.assertEqual(p.wait(5),0)
        # Each run failed where it should: runs 1, 6 and 8 before the RCI, run 3 at its five answers.
        self.assertEqual((steps.read_text(),renames.read_text(),len(calls.read_text())),('','',10))
        self.assertEqual((self.server.requests.count('/rci/show/interface'),len(self.server.posts)),(4,1))
        self.clean()

    def test_full_run_folder_loop_mqtt(self):
        # The file for mosquitto_pub's messages: run 2 fails there after run 1 did, one line, as
        # above. Then a 'once' between runs 2 and 3 publishes and keeps its result in $RUNDIR/last,
        # which is newer than the FULL the loop passes on: run 3 fails there again and logs.
        full='%s cannot be written'%self.box.rundir
        pubs=pathlib.Path(self.box.tmp.name)/'pubs'
        self.box.tool('mosquitto_pub','echo x >> "%s"\n'%pubs)
        self.box.configure(TRANSPORT='mqtt',SOURCE='keenetic',BASE_TOPIC='presence',BROKER='127.0.0.1',INTERVAL='5')
        self.box.rundir.mkdir(mode=0o700);(self.box.rundir/'last').mkdir();(self.box.rundir/'error').mkdir()
        steps=self.after_runs(':','rmdir last error && %s "%s" once; mkdir error'%(' '.join(self.box.shell),SCRIPT))
        p=self.box.start('run')
        try:
            deadline=time.monotonic()+16
            while len(self.lines())<4 and time.monotonic()<deadline: time.sleep(0.1)
            self.assertEqual(self.lines(),['started: mqtt every 5 seconds',full,'mqtt: snapshots are published',full])
        finally:
            p.send_signal(signal.SIGTERM)
            self.assertEqual(p.wait(5),0)
        self.assertEqual((steps.read_text(),len(pubs.read_text().splitlines())),('',1))
        self.assertEqual(self.server.requests.count('/rci/show/interface'),4)  # 3 runs and the once: all got to the file
        self.clean()

    def test_hanging_receiver_and_rci(self):
        self.box.configure(INTERVAL='6')
        self.server.answer=('hang',b'')
        t=time.monotonic();r=self.box.run('once')
        self.assertEqual(r.returncode,1);self.assertLess(time.monotonic()-t,6.5)
        self.assertIn('no answer in',self.box.log())
        self.server.answer=(200,b'');self.server.scenario['show/associations']='hang'
        t=time.monotonic();r=self.box.run('dump')
        self.assertLess(time.monotonic()-t,4.5)  # RCI_TIMEOUT 3 s, then the rest has no time left
        self.assertIs(core.parse_payload(r.stdout)['complete'],False)
        self.clean(r.stdout,r.stderr)

    def test_no_send_without_time_left(self):
        # A jq that takes 1.3 s a call: the two checks of the configuration pass the first half of the
        # interval, so no other request is made, and building the snapshot then leaves less than a
        # second to send. Each sleep is a floor, so a slow machine cannot make the send happen.
        self.box.tool('jq','/bin/sleep 1.3\nexec %s "$@"\n'%shutil.which('jq'))
        self.box.configure(INTERVAL='5')
        t=time.monotonic();r=self.box.run('once')
        # A failure once came with exit code 1 and an empty log: a shell or jq error would show only on
        # the script's stderr, so the exit code and log checks carry it.
        e=r.stderr.decode(errors='replace')
        self.assertEqual(r.returncode,1,e);self.assertLess(time.monotonic()-t,8)
        self.assertEqual(self.server.posts,[])
        self.assertIn('webhook: no time was left to send in this interval',self.box.log(),e)

    def test_failed_lock_and_jq_are_logged(self):
        # Both ended a run with 1 and an empty log; now each is logged once while it lasts.
        real=shutil.which('jq')
        tools={'flock':('exit 1\n','the lock %s/lock cannot be taken'%self.box.rundir),
               'jq':('case " $* " in *" --slurpfile rc "*) exit 5 ;; esac\nexec %s "$@"\n'%real,'the snapshot cannot be built (jq exit code 5)')}
        for tool,(script,line) in tools.items():
            with self.subTest(tool):
                f=self.box.bin/tool;old=f.read_bytes() if f.exists() else None
                self.box.tool(tool,script)
                try:
                    for _ in range(2):
                        r=self.box.run('once');self.assertEqual(r.returncode,1,r.stderr)
                    self.assertEqual(self.box.log().count('-p daemon.err -- '+line),1,self.box.log()[-300:])
                    self.assertEqual(self.server.posts,[])
                    self.clean(r.stdout,r.stderr)
                finally:
                    if old is None: f.unlink()
                    else: f.write_bytes(old)
        r=self.box.run('once');self.assertEqual(r.returncode,0,r.stderr)
        self.assertTrue(self.box.log().rstrip().endswith('webhook: snapshots are accepted'),self.box.log()[-200:])
        self.box.tool('jq',tools['jq'][0])
        r=self.box.run('dump');self.assertEqual(r.returncode,1);self.assertIn(tools['jq'][1],r.stderr.decode())

    def test_configuration_errors(self):
        for kw,text in [({'TRANSPORT':'x'},'TRANSPORT must be'),({'INTERVAL':'4'},'INTERVAL must be'),
                ({'WEBHOOK_URL':'ftp://x'},'WEBHOOK_URL is not set'),({'WEBHOOK_URL':'http://h/a"b'},'contains a quote'),
                ({'TRANSPORT':'mqtt','SOURCE':'a b'},'SOURCE must')]:
            with self.subTest(text):
                self.box.configure(**kw);r=self.box.run('once')
                self.assertEqual(r.returncode,1);self.assertIn(text,r.stderr.decode())
                self.clean(r.stdout,r.stderr)

    def test_example_configuration_is_refused_until_the_address_is_filled_in(self):
        # Home Assistant answers 200 to a webhook it does not know, so a placeholder address would
        # look like a working setup: the shipped file leaves it empty instead.
        self.box.conf.write_bytes((root/'keenetic/presence-publisher.conf').read_bytes())
        r=self.box.run('once')
        self.assertEqual(r.returncode,1);self.assertIn('WEBHOOK_URL is not set',r.stderr.decode())
        self.assertEqual(self.server.posts,[])

    def test_loop_keeps_its_rhythm_and_stops(self):
        # Every send fails: one line for three, as each run gets the result of the one before
        # from $RUNDIR/last, which the loop's own memory (LAST, for a full /tmp only) must not hide.
        # The rhythm is checked on the starts of the runs (the call of flock, their first step): the
        # sends come after a run's own work, whose time varies, so their gaps are checked loosely.
        self.box.configure(INTERVAL='5');self.server.answer=(500,b'');self.box.mark_runs()
        p=self.box.start('run')
        try:
            deadline=time.monotonic()+13
            while len(self.server.posts)<3 and time.monotonic()<deadline: time.sleep(0.1)
            self.assertGreaterEqual(len(self.server.posts),3)
            m=self.server.marks;starts=[b-a for a,b in zip(m,m[1:])]
            self.assertGreaterEqual(len(starts),2,m)
            # The loop sleeps the whole seconds left of the interval, so the next run starts 4 to 5 s
            # after the one before; 0.3 s is for the forks and the curl of the stand-in.
            for g in starts: self.assertTrue(4<g<=5.3,starts)
            gaps=[b['time']-a['time'] for a,b in zip(self.server.posts,self.server.posts[1:])]
            for g in gaps: self.assertTrue(3<g<7,gaps)
        finally:
            p.send_signal(signal.SIGTERM)
            self.assertEqual(p.wait(5),0)
        self.assertEqual(self.lines(),['started: webhook every 5 seconds','webhook: HTTP error 500'])
        self.clean()

if __name__=='__main__':
    unittest.main()
