"""Build a read-only Wi-Fi presence publisher (protocol version 1, docs/protocol.md): a RouterOS script that
collects access point interfaces, their stations (they point at interface ids of the same snapshot) and DHCP
leases, and sends them as JSON by /iot mqtt publish or by /tool fetch (HTTP POST to a Home Assistant webhook).
Needs RouterOS 7.17 or newer (:serialize option json.no-string-conversion)."""
import argparse,json,os,re,signal,tempfile
from pathlib import Path
def quote(value):  # RouterOS string literal: bytes outside printable ASCII, and \ " $, are written as \XX, so the script stays ASCII and $ is never expanded.
    return '"' + ''.join(chr(b) if 32 <= b < 127 and chr(b) not in '\\"$' else '\\%02X'%b for b in value.encode()) + '"'

FETCH_POLICY='ftp,read,write,test'  # /tool fetch is not documented to need less; the forums report ftp.
VERSION='0.1'  # of the generated script; sent as "publisher", which diagnostics redact
LIMIT={'mqtt':32000,'fetch':64000}  # message size limits of RouterOS (32 KB for MQTT since 7.18, 64 KB for an HTTP body), with a margin
AP_MODES=('ap','ap-bridge','bridge','wds-slave')  # access point modes of /interface wifi (ap) and /interface wireless (ap-bridge, bridge, wds-slave)

REMIND=600  # seconds between the log lines of a send that keeps failing
SEND={'mqtt':'/iot mqtt publish ','fetch':'/tool fetch '}  # start of the send command; an update looks for it in the installed source


def interval(transport):  # scheduler period in seconds, also the snapshot's "interval"; slower for fetch: a hung fetch can run up to ~10 s
    return 10 if transport=='mqtt' else 15

def publish(config,source,transport):
    if transport=='mqtt':
        send=SEND[transport]+'broker='+quote(config['broker'])+' topic='+quote(config['base_topic']+'/sources/'+source)+' message=$message retain=no'
    else:  # fetch gives up after its 10 s idle timeout
        send=SEND[transport]+'url='+quote(config['webhook_url'])+' http-method=post http-header-field="Content-Type: application/json" http-data=$message output=none'
    # A failed send is logged only by a run whose run count is a multiple of the runs in REMIND seconds: a lasting failure
    # writes one line every REMIND seconds, the first within REMIND. The script keeps no state between runs: RouterOS
    # keeps the global variables of a scheduled script only with the policy "policy" (CHR 7.17 and 7.25.1). The error
    # text names no address.
    name='presence-'+source
    return (':onerror e in={ '+send+' } do={ :if (([/system script get [find where name='+quote(name)+'] run-count] % '
            +str(REMIND//interval(transport))+')=0) do={ :log warning ('+quote(name+': snapshot not sent: ')+'.$e) } }')

def body(config,source,table='wifi',transport='mqtt'):
    menu={'wifi':'/interface wifi','wireless':'/interface wireless','capsman':'/caps-man interface'}[table]
    registration={'wifi':'/interface wifi registration-table','wireless':'/interface wireless registration-table','capsman':'/caps-man registration-table'}[table]
    ssidkey='ssid' if table=='wireless' else 'configuration.ssid'
    fields='name,mac-address,master-interface,disabled'
    if table!='wireless': fields+=',bound'  # /interface wireless has no bound property: a proplist naming it fails (RouterOS 7.25, legacy wireless package)
    # /caps-man interface has no ssid property (RouterOS 7.25.1): configuration.ssid holds an SSID set on the interface itself,
    # empty when it comes from the configuration profile, which is read below.
    fields+=','+ssidkey
    if table=='wifi': fields+=',inactive,configuration.mode,datapath.bridge,datapath.vlan-id'
    elif table=='wireless': fields+=',mode,vlan-mode,vlan-id'
    else: fields+=',configuration'
    # $other: names of interfaces known not to be in access point mode; their stations are left out silently.
    # A station on any other interface that was not listed (unreadable mode, empty SSID) makes the snapshot incomplete.
    lines=[':local interfaces [:toarray ""]',':local stations [:toarray ""]',':local hosts [:toarray ""]',':local complete true',':do {',f':local radios [{menu} print as-value proplist={fields}]',':local known [:toarray ""]',':local other [:toarray ""]']
    lines += [':foreach radio in=$radios do={',':local name [:tostr ($radio->"name")]',f':local ssid [:tostr ($radio->{quote(ssidkey)})]']
    if table=='capsman':  # legacy CAPsMAN interfaces are always access points
        lines += [':if ([:len $ssid]=0) do={ :local profile ($radio->"configuration"); :if ([:len $profile]>0) do={ :set ssid [/caps-man configuration get [find where name=$profile] ssid] } }',':local ap true']
    else:
        lines += [':local mode [:tostr ($radio->'+quote('configuration.mode' if table=='wifi' else 'mode')+')]']
        # wifi: ap is the default mode, and RouterOS returns nothing for a mode set neither on the interface nor in its profile.
        if table=='wifi': lines += [':if ([:len $mode]=0) do={ :set mode "ap" }']
        lines += [':local ap ('+' || '.join(f'$mode="{m}"' for m in AP_MODES)+')',':if (!$ap && [:len $mode]>0) do={ :set ($other->$name) true }']
    # running: wifi needs bound and not inactive (an interface can be bound but not on air); CAPsMAN has bound (false while the CAP
    # is offline); wireless has no usable flag (its running flag needs a client), so running is left out there.
    running={'wifi':'(($radio->"bound")=true && ($radio->"inactive")!=true)','capsman':'(($radio->"bound")=true)','wireless':'true'}[table]
    lines += [':if ($ap && [:len $ssid]>0) do={',':local id [:tostr ($radio->"mac-address")]',':if ([:len $id]=0) do={ :set id $name }',':set ($known->$name) $id',':local record {"id"=$id;"ssid"=$ssid}',
              ':if ($name!=$id) do={ :set ($record->"name") $name }',':if (($radio->"disabled")=true) do={ :set ($record->"enabled") false }',
              f':local running {running}',
              # A virtual interface whose master is disabled cannot serve clients.
              ':local master [:tostr ($radio->"master-interface")]',':if ([:len $master]>0 && $master!="none") do={ :foreach parent in=$radios do={ :if (($parent->"name")=$master && ($parent->"disabled")=true) do={ :set running false } } }',
              ':if (!$running) do={ :set ($record->"running") false }',
              ':local bridge [:tostr ($radio->"datapath.bridge")]',':if ([:len $bridge]=0) do={ :foreach port in=[/interface bridge port print as-value proplist=interface,bridge where interface=$name] do={ :set bridge [:tostr ($port->"bridge")] } }',
              ':if ([:len $bridge]>0) do={ :set ($record->"bridge") $bridge }']
    if table=='wifi': lines += [':local vlan ($radio->"datapath.vlan-id")',':if ([:len [:tostr $vlan]]>0) do={ :set ($record->"vlan") $vlan }']
    # wireless: vlan-id is 1 with vlan-mode=no-tag when no VLAN is used.
    elif table=='wireless': lines += [':local vlanmode [:tostr ($radio->"vlan-mode")]',':if ([:len $vlanmode]>0 && $vlanmode!="no-tag" && [:len [:tostr ($radio->"vlan-id")]]>0) do={ :set ($record->"vlan") ($radio->"vlan-id") }']
    lines += [':set ($interfaces->[:len $interfaces]) $record','}','}']
    cond=' where authorized=yes' if table=='wifi' else ''
    lines += [f':foreach row in=[{registration} print as-value proplist=mac-address,interface{cond}] do={{',':local ifname [:tostr ($row->"interface")]',':local id ($known->$ifname)',
              ':if ([:typeof $id]="str") do={ :set ($stations->[:len $stations]) {"mac"=[:tostr ($row->"mac-address")];"interface"=$id} } else={ :if ([:typeof ($other->$ifname)]="nothing") do={ :set complete false } }','}','} on-error={ :set complete false }']
    # DHCP is optional enrichment, never evidence of presence or source completeness. A field without a value is left out:
    # the lease comment is the owner's name for the client (label), host-name the name the client sent (hostname).
    lines += [':do { :foreach lease in=[/ip dhcp-server lease print as-value proplist=mac-address,address,host-name,comment where status="bound"] do={ :local mac [:tostr ($lease->"mac-address")]; :if ([:len $mac]>0) do={ :local host {"mac"=$mac}; '
              ':local value [:tostr ($lease->"address")]; :if ([:len $value]>0) do={ :set ($host->"ip") $value }; :set value [:tostr ($lease->"host-name")]; :if ([:len $value]>0) do={ :set ($host->"hostname") $value }; '
              ':set value [:tostr ($lease->"comment")]; :if ([:len $value]>0) do={ :set ($host->"label") $value }; :set ($hosts->[:len $hosts]) $host } } } on-error={}']
    def payload(complete,stations): return '{"version"=1;"interval"='+str(interval(transport))+';"publisher"='+quote('routeros-'+table+' '+VERSION)+';"complete"='+complete+';"interfaces"=$interfaces;"stations"='+stations+'}'
    serialize=':set message [:serialize to=json options=json.no-string-conversion value=$payload]'
    limit=str(LIMIT[transport])
    lines += [':local payload '+payload('$complete','$stations'),':if ([:len $hosts]>0) do={ :set ($payload->"hosts") $hosts }',':local message ""',serialize,
              # Over the platform's limit: drop hosts first, then the stations, which makes the snapshot incomplete (protocol 4.3).
              ':if ([:len $message]>'+limit+') do={ :set payload '+payload('$complete','$stations')+'; '+serialize+' }',
              ':if ([:len $message]>'+limit+') do={ :set payload '+payload('false','[:toarray ""]')+'; '+serialize+' }',
              publish(config,source,transport)]
    return '\n'.join(lines)

def generate(config,source,table='wifi',install=False,transport='mqtt'):
    name='presence-'+source
    policy='read,write,test' if transport=='mqtt' else FETCH_POLICY
    period=str(interval(transport))+'s'
    # Older RouterOS would accept the script but fail on every run, on the :serialize option. :parse alone does not check
    # arguments (RouterOS 7.17), running the parsed code does.
    lines = [':do { :local check [:parse '+quote(':serialize to=json options=json.no-string-conversion value=1')+']; :local result [$check] } on-error={ :error "RouterOS 7.17 or newer is needed" }']
    if install:
        lines += [':if ([:len [/system script find where name='+quote(name)+']] != 0 || [:len [/system scheduler find where name='+quote(name)+']] != 0) do={ :error "Presence already installed" }',
                  '/system script add name='+quote(name)+' policy='+policy+' source='+quote(body(config,source,table,transport)),
                  '/system scheduler add name='+quote(name)+' interval='+period+' start-time=startup policy='+policy+' on-event='+quote('/system script run '+name)]
    else:
        # Both must exist before anything changes: without the scheduler the new source would never run.
        # The script states the scheduler period as "interval", so the scheduler is set to it as well. The policies stay,
        # and they belong to the installed transport (fetch also needs ftp): an installed publisher whose source lacks
        # this transport's send command is refused, a switch needs a new install. :find gives nil when the text is
        # missing and 0 when it starts the source, so its type is tested, not its value.
        lines += [':if ([:len [/system script find where name='+quote(name)+']] != 1) do={ :error "Expected one existing presence script" }',
                  ':if ([:len [/system scheduler find where name='+quote(name)+']] != 1) do={ :error "Expected one existing presence scheduler" }',
                  ':if ([:typeof [:find [/system script get [find where name='+quote(name)+'] source] '+quote(SEND[transport])+']] != "num") do={ :error '
                  +quote('Installed '+name+' does not use --transport '+transport+': remove its script and scheduler and generate with --install')+' }',
                  '/system script set [find where name='+quote(name)+'] source='+quote(body(config,source,table,transport)),
                  '/system scheduler set [find where name='+quote(name)+'] interval='+period]
    return ':if ([/system identity get name] = '+quote(source)+') do={ '+ '; '.join(lines)+' } else={ :error "Wrong router" }\n'

def read_config(path):  # the parsed JSON object, or an error message; json detects UTF-8, UTF-16 and UTF-32 (PowerShell 5.1 writes UTF-16)
    try: config=json.loads(Path(path).read_bytes())
    except OSError as e: return None,'%s cannot be read: %s'%(path,e.strerror or e)
    except ValueError as e: return None,'%s is not valid JSON: %s'%(path,e)
    if not isinstance(config,dict): return None,'%s must hold a JSON object'%path
    # json accepts a lone UTF-16 surrogate ("\ud800", or unpaired in a UTF-16 file), which has no UTF-8 form.
    try: json.dumps(config,ensure_ascii=False).encode('utf-8')
    except UnicodeEncodeError as e: return None,'%s is not valid JSON: %s'%(path,e)
    return config,None

def write_output(path,data):  # a temporary file in the same folder, renamed over FILE: on an error FILE is left as it was
    temp=None
    try:  # mkstemp inside: a signal right after it (see stop) still removes the file
        fd,temp=tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)),prefix='.'+os.path.basename(path)+'.')
        with os.fdopen(fd,'wb') as f: f.write(data)
        os.replace(temp,path)  # mkstemp's mode 0600 stays: a webhook script holds the secret webhook address
    except BaseException:
        if temp: os.unlink(temp)
        raise

if __name__=='__main__':
    p=argparse.ArgumentParser(description='Print the RouterOS commands that install or update the read-only presence publisher (RouterOS 7.17 or newer).')
    p.add_argument('config',help='JSON file: base_topic and broker for mqtt, webhook_url for fetch')
    p.add_argument('source',help='router identity (/system identity name), also the source name in Home Assistant')
    p.add_argument('--table',choices=['wifi','wireless','capsman'],default='wifi',help='Wi-Fi menu: wifi (/interface wifi), wireless (/interface wireless) or capsman (/caps-man)')
    p.add_argument('--install',action='store_true',help='create the script and scheduler; without it the script source and the scheduler interval are replaced, the policy stays, so the installed transport must be the same')
    p.add_argument('--transport',choices=['mqtt','fetch'],default='mqtt',help='mqtt (needs the IoT package) or fetch (HTTP POST to a Home Assistant webhook)')
    p.add_argument('-o','--output',metavar='FILE',help='write the commands to FILE (UTF-8) instead of printing them, - prints them; nothing is written on an error')
    a=p.parse_args()
    # TERM and HUP end Python without unwinding, which would leave write_output's temporary file
    # (it holds the webhook address) behind; as SystemExit they unwind like Ctrl+C. Windows has no HUP.
    def stop(signum,frame): raise SystemExit(128+signum)
    for name in ('SIGTERM','SIGHUP'):
        if hasattr(signal,name): signal.signal(getattr(signal,name),stop)
    config,error=read_config(a.config)
    if error: p.error(error)
    text=lambda key: config.get(key) if isinstance(config.get(key),str) else ''
    # No white space or line break anywhere, as in the shell publishers: a copied address often ends with a space.
    if a.transport=='fetch' and not re.fullmatch(r'https?://\S+',text('webhook_url')): p.error('--transport fetch needs "webhook_url" in the configuration: the source\'s http:// or https:// address from Home Assistant, Configure > Show webhook addresses, without spaces or line breaks')
    if a.transport=='mqtt' and not text('broker').strip(): p.error('--transport mqtt needs "broker" in the configuration: the name of the RouterOS MQTT broker')
    if not re.fullmatch(r'[A-Za-z0-9_-]+',a.source): p.error('the source (router identity) must consist of A-Z, a-z, 0-9, _ and -, as a source name in Home Assistant')
    if a.transport=='mqtt' and not re.fullmatch(r'[A-Za-z0-9_/-]*[A-Za-z0-9_-]',text('base_topic')): p.error('--transport mqtt needs "base_topic" in the configuration: A-Z, a-z, 0-9, _, - and /, not ending with /')
    out=generate(config,a.source,a.table,a.install,a.transport)
    if a.output=='': p.error('-o needs a file name')
    if a.output not in (None,'-'):
        try: same=os.path.samefile(a.output,a.config)
        except OSError: same=False  # the output file does not exist yet
        if same: p.error('%s is the configuration file: choose another output file'%a.output)
    if a.output in (None,'-'): print(out,end='')
    else:  # bytes, so Windows adds no carriage returns
        try: write_output(a.output,out.encode('utf-8'))
        except OSError as e: p.error('%s cannot be written: %s'%(a.output,e.strerror or e))
