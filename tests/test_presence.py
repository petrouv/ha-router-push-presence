import importlib.util,json,pathlib,unittest
p=pathlib.Path(__file__).resolve().parents[1]/'custom_components/router_push_presence/core.py'
s=importlib.util.spec_from_file_location('presence_core',p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
MAC='AA:BB:CC:DD:EE:FF'
def ap(i,ssid='Home',enabled=True,running=True):return {'id':i,'ssid':ssid,'enabled':enabled,'running':running}
def snap(aps,on=None,complete=True,interval=10):
    return {'version':1,'interval':interval,'complete':complete,'interfaces':aps,'stations':[{'mac':MAC,'interface':on}] if on else []}
class TestPresence(unittest.TestCase):
    def setUp(self):
        self.e=m.Engine();self.cfg={MAC:{'sources':['a'],'ssids':['Home'],'away_delay':600}}
    def feed(self,t,source='a',ssid='Home',present=False,available=True,enabled=True,complete=True,key='ap1',interval=10):
        return self.e.snapshot(source,json.dumps(snap([ap(key,ssid,enabled,available)],key if present else None,complete,interval)),t)
    def send(self,t,data,source='a'):
        self.assertIsNone(self.e.snapshot(source,json.dumps(data),t))
    def state(self,t,count_down=False):return self.e.evaluate(self.cfg,t,count_down=count_down)[MAC]
    def test_ssid_without_clients(self):
        self.feed(0);self.assertEqual(self.e.ssid_choices(['a']),['Home']);self.assertEqual(self.state(0),'unknown')
    def test_presence_and_departure(self):
        self.feed(0,present=True);self.assertEqual(self.state(0),'home')
        for t in range(10,611,10):self.feed(t);v=self.state(t)
        self.assertEqual(v,'not_home')
    def test_source_scope(self):
        self.feed(0);self.feed(0,source='b',present=True);self.assertEqual(self.state(0),'unknown')
    def test_ssid_scope_and_rename(self):
        self.feed(0,ssid='Guest',present=True);self.assertEqual(self.state(0),'unavailable')
    def test_any_ssid(self):
        self.cfg[MAC]['ssids']=[];self.feed(0,ssid='Guest',present=True);self.assertEqual(self.state(0),'home')
    def test_source_failure_positive_wins(self):
        self.cfg[MAC]['sources']=['a','b'];self.feed(0,present=True);self.assertEqual(self.state(0),'home')
        self.feed(10);self.assertEqual(self.state(10),'unavailable')
    def feed_aps(self,t,aps,present_on=None):
        return self.e.snapshot('a',json.dumps(snap([ap(k,running=a) for k,a in aps],present_on)),t)
    def test_counted_missing_ap_is_unavailable(self):
        self.feed(0);self.state(0,True);self.feed(10,key='new');self.assertEqual(self.state(10,True),'unavailable')
        self.feed(20,available=False);self.assertEqual(self.state(20,True),'unavailable')  # also down, but unavailable anyway: catalogued AP 'new' is still missing, so this does not isolate a down AP
    def test_counted_down_ap_is_unavailable(self):
        self.feed_aps(0,[('ap1',True),('ap2',False)]);self.assertEqual(self.state(0,True),'unavailable')
    def test_missing_ap_ignored(self):
        self.feed_aps(0,[('ap1',True),('ap2',True)]);self.state(0)
        self.feed_aps(10,[('ap1',True)]);self.assertEqual(self.state(10),'unknown')
        self.feed_aps(610,[('ap1',True)]);self.assertEqual(self.state(610),'not_home')
    def test_down_ap_ignored(self):
        self.feed_aps(0,[('ap1',True),('ap2',False)]);self.assertEqual(self.state(0),'unknown')
        self.feed_aps(600,[('ap1',True),('ap2',False)]);self.assertEqual(self.state(600),'not_home')
    def test_down_ap_ignored_all_aps_down_is_unavailable(self):
        self.feed(0,available=False);self.assertEqual(self.state(0),'unavailable')
        self.feed_aps(10,[('ap1',False),('ap2',False)]);self.assertEqual(self.state(10),'unavailable')
    def test_down_ap_ignored_client_of_failed_ap_leaves_after_away_delay(self):
        self.feed_aps(0,[('ap1',True),('ap2',True)],present_on='ap2');self.assertEqual(self.state(0),'home')
        self.feed_aps(10,[('ap1',True),('ap2',False)]);self.assertEqual(self.state(10),'home')
        self.feed_aps(609,[('ap1',True),('ap2',False)]);self.assertEqual(self.state(609),'home')
        self.feed_aps(610,[('ap1',True),('ap2',False)]);self.assertEqual(self.state(610),'not_home')
    def test_only_disabled_ap_is_unavailable(self):
        self.feed(0,enabled=False);self.assertEqual(self.state(0),'unavailable')
    def test_station_on_disabled_or_down_ap_is_home(self):
        # A station row is observed presence; AP flags are only expectations and may be stale or misread (protocol 3.2, Presence).
        for count_down in (False,True):
            for flags in ({'enabled':False},{'available':False}):
                self.setUp();self.feed(0,present=True,**flags);self.assertEqual(self.state(0,count_down),'home',(count_down,flags))
    def test_expiry(self):
        self.feed(0,present=True);self.state(0);self.assertEqual(self.state(46),'unavailable')
    def test_unsupported_protocol_rejected(self):
        self.assertEqual(self.e.snapshot('a',json.dumps(dict(snap([]),version=99)),0),'version is not 1')
    def test_non_object_and_retained_payloads_refused(self):
        self.assertEqual(self.e.snapshot('a','[]',0),'not a JSON object')
        self.assertEqual(self.e.snapshot('a','{}',0,True),'retained message')
    def test_refresh_removes_missing_ap_and_preserves_filter(self):
        self.feed(0);self.feed(10,key='replacement')
        self.assertEqual(self.state(10,True),'unavailable')
        self.e.refresh_catalog('a',10,self.cfg)
        self.assertEqual(set(self.e.catalog['a']),{'replacement'})
        self.assertEqual(self.cfg[MAC]['ssids'],['Home'])
        self.assertEqual(self.state(10,True),'unknown')
    def test_refresh_rejects_stale_incomplete_and_missing_sources(self):
        self.feed(0)
        for source,now in [('a',46),('missing',0)]:
            with self.assertRaises(ValueError):self.e.refresh_catalog(source,now,self.cfg)
        self.feed(50,complete=False,key='new')
        before=dict(self.e.catalog['a'])
        with self.assertRaises(ValueError):self.e.refresh_catalog('a',50,self.cfg)
        self.assertEqual(self.e.catalog['a'],before)
    def test_refresh_is_source_scoped_and_restarts_absence_timer(self):
        self.feed(0);self.feed(0,source='b');self.state(0)
        self.feed(30,key='new');self.e.refresh_catalog('a',30,self.cfg)
        self.assertEqual(set(self.e.catalog['b']),{'ap1'})
        self.assertFalse(self.e.absent)
    def test_refresh_restarts_only_trackers_of_that_source(self):
        other='11:22:33:44:55:66'
        self.cfg={MAC:{'sources':['a'],'ssids':['Home'],'away_delay':20},
                  other:{'sources':['b'],'ssids':['Home'],'away_delay':20},
                  'both':{'sources':['a','b'],'ssids':['Home'],'away_delay':20}}
        for t in (0,10,20):self.feed(t);self.feed(t,source='b');states=self.e.evaluate(self.cfg,t)
        self.assertEqual(states,{MAC:'not_home',other:'not_home','both':'not_home'})
        self.e.refresh_catalog('b',20,self.cfg)
        self.assertEqual(set(self.e.absent),{MAC})
        states=self.e.evaluate(self.cfg,20)
        self.assertEqual(states,{MAC:'not_home',other:'unknown','both':'unknown'})
        self.feed(40);self.feed(40,source='b')
        self.assertEqual(self.e.evaluate(self.cfg,40),{MAC:'not_home',other:'not_home','both':'not_home'})

    # Freshness and the away-delay floor (protocol 3.5 and 8, rule 6).
    def test_freshness_follows_the_interval(self):
        self.feed(0,present=True,interval=60);self.assertEqual(self.state(0),'home')
        self.assertEqual(self.state(180),'home');self.assertEqual(self.state(181),'unavailable')
        self.feed(200,present=True,interval=10);self.assertEqual(self.state(245),'home');self.assertEqual(self.state(246),'unavailable')
        self.assertTrue(self.e.can_refresh_catalog('a',245));self.assertFalse(self.e.can_refresh_catalog('a',246))
    def test_delay_floor_is_twice_the_slowest_interval_with_interfaces(self):
        self.cfg[MAC]['away_delay']=10
        self.feed(0,interval=60);self.assertEqual(self.state(0),'unknown')
        self.feed(60,interval=60);self.assertEqual(self.state(60),'unknown')
        self.feed(120,interval=60);self.assertEqual(self.state(119),'unknown');self.assertEqual(self.state(120),'not_home')
    def test_source_without_interfaces_does_not_raise_the_delay(self):
        self.cfg[MAC].update(sources=['a','b'],away_delay=10)
        self.send(0,{'version':1,'interval':300,'hosts':[{'mac':MAC,'ip':'10.0.0.2'}]},'b');self.feed(0)
        self.assertEqual(self.state(0),'unknown')  # 'b' is neutral: it neither confirms nor blocks absence
        self.feed(10);self.assertEqual(self.state(10),'unknown');self.feed(20);self.assertEqual(self.state(20),'not_home')  # 2 x 10 s, not 2 x 300 s
    def test_not_home_holds_when_the_delay_grows(self):
        self.cfg[MAC]['away_delay']=20
        for t in (0,10,20):self.feed(t)
        self.assertEqual(self.state(0),'unknown');self.assertEqual(self.state(20),'not_home')
        self.feed(30,interval=100);self.assertEqual(self.state(30),'not_home')  # floor is now 200 s
        self.e.refresh_catalog('a',30,self.cfg);self.assertEqual(self.state(30),'unknown')  # a restart takes it back
        self.assertEqual(self.state(229),'unknown');self.assertEqual(self.state(230),'not_home')

    # Scenarios with an access point that drops out of the snapshots: it takes no part.
    def run_scenario(self,ssids,sources,steps,refresh_at=None,count_down=False):
        self.cfg={MAC:{'sources':sources,'ssids':ssids,'away_delay':600}};out=[]
        def tick(t,feeds):
            for src,data in feeds.items():self.send(t,data,src)
            if refresh_at==t:
                for src in feeds:self.e.refresh_catalog(src,t,self.cfg)
            return self.e.evaluate(self.cfg,t,count_down=count_down)[MAC]
        for t,feeds in steps:out.append(tick(t,feeds))
        t_last,feeds=steps[-1]
        for t in range(t_last+10,t_last+611,10):last=tick(t,feeds)
        return ' > '.join(out+[last])
    H1,G=ap('h1'),ap('g','Guest')
    def test_only_guest_interface_disappears(self):
        steps=[(0,{'a':snap([self.H1,self.G])}),(10,{'a':snap([self.H1])})]
        self.assertEqual(self.run_scenario(['Home','Guest'],['a'],steps),'unknown > unknown > not_home')
        self.setUp();self.assertEqual(self.run_scenario(['Home','Guest'],['a'],steps,count_down=True),'unknown > unavailable > unavailable')
    def test_client_was_home_on_the_vanished_interface(self):
        steps=[(0,{'a':snap([self.H1,self.G],on='g')}),(10,{'a':snap([self.H1])})]
        self.assertEqual(self.run_scenario(['Home','Guest'],['a'],steps),'home > home > not_home')
        self.setUp();self.assertEqual(self.run_scenario(['Home','Guest'],['a'],steps,count_down=True),'home > unavailable > unavailable')
    def test_catalog_refresh_releases_a_counted_missing_interface(self):
        steps=[(0,{'a':snap([self.H1,self.G])}),(10,{'a':snap([self.H1])})]
        for count_down in (False,True):
            self.setUp();self.assertEqual(self.run_scenario(['Home','Guest'],['a'],steps,10,count_down),'unknown > unknown > not_home',count_down)
    def test_only_selected_ssid_disappears(self):
        # Protocol 3.2: absence needs a matching interface listed now, enabled and running, and a catalog entry
        # never supplies one; so a refresh cannot release this tracker, it only takes the SSID off the choices.
        gone=[(0,{'a':snap([self.H1,self.G])}),(10,{'a':snap([self.H1])})];back=gone+[(20,{'a':snap([self.H1,self.G])})]
        for count_down in (False,True):
            for refresh_at in (None,10):
                case=(count_down,refresh_at)
                self.setUp();self.assertEqual(self.run_scenario(['Guest'],['a'],gone,refresh_at,count_down),'unknown > unavailable > unavailable',case)
                self.assertEqual(self.e.ssid_choices(['a']),['Home'] if refresh_at else ['Guest','Home'],case);self.assertEqual(self.cfg[MAC]['ssids'],['Guest'])
                # The kept filter is what lets the tracker work again once the interface is back.
                self.setUp();self.assertEqual(self.run_scenario(['Guest'],['a'],back,refresh_at,count_down),'unknown > unavailable > unknown > not_home',case)
    def test_source_that_had_guest_sends_no_interfaces(self):
        steps=[(0,{'a':snap([self.G]),'b':snap([self.H1])}),(10,{'a':snap([]),'b':snap([self.H1])})]
        self.assertEqual(self.run_scenario(['Home','Guest'],['a','b'],steps),'unknown > unknown > not_home')
        self.setUp();self.assertEqual(self.run_scenario(['Home','Guest'],['a','b'],steps,count_down=True),'unknown > unavailable > unavailable')
    def test_renamed_ssid_is_no_longer_signalled(self):
        steps=[(0,{'a':snap([self.H1,self.G],on='g')}),(10,{'a':snap([self.H1,ap('g','Guest2')],on='g')})]
        for count_down in (False,True):
            self.setUp();self.assertEqual(self.run_scenario(['Home','Guest'],['a'],steps,count_down=count_down),'home > home > not_home',count_down)
if __name__=='__main__':unittest.main()
