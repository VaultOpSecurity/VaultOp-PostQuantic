"""VaultOp public-network kit: a key-destroyed vault (ladder + feeder + pocket) on testnet4 or mainnet, through
mempool.space. Deposit any amount; the vault is built from what arrives, its keys are destroyed, and then you
withdraw what you want, when you want. Resumable: after any stop, run the same command again.

    python3 vault_public.py plan --network testnet4 --return ADDRESS [--feerate N] [--level 80] [--amount SATS]
    python3 vault_public.py run                 # waits for the deposit, builds and seals the vault
    python3 vault_public.py withdraw AMOUNT     # pays AMOUNT sats (nearest step of the vault) to the return address
    python3 vault_public.py close               # releases everything left to the return address
    python3 vault_public.py status              # what has happened, with explorer links
    python3 vault_public.py sweep               # moves any funds still under a live key to the return address

Everything lives in ./trial/ (state.pkl holds live keys until the end: keep it private).
The chain secrets are destroyed after every release is validated and before any is broadcast."""
import argparse, hashlib, json, os, pickle, secrets, shutil, struct, sys, time, urllib.request, urllib.error
import socket
if not os.environ.get('VAULT_ALLOW_IPV6'):                     # IPv4 only: on 10 Dec 2026 IPv6 connects hung inside WSL
    _gai = socket.getaddrinfo
    socket.getaddrinfo = lambda host, port, family=0, *a, **k: _gai(host, port, socket.AF_INET, *a, **k)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ripemd_fallback
ripemd_fallback.install()
PQSB = os.environ.get('PQSB_HOME', os.path.join(HERE, 'PQSB', 'pqai-btc-everything', 'implementation-app'))
sys.path.insert(0, PQSB)
from qsb2 import check, ecc
from qsb2.cli import _p2wsh_lock
from qsb2.tx import Tx, Input, parse_tx, script_of_address, segwit_address, p2wsh_address
from qsb2.script import push, num, hash160
from vaultop_search import search_fixed_sequence

DIR = STATE = None

def set_dir(d):
    global DIR, STATE
    DIR = os.path.abspath(d); STATE = os.path.join(DIR, 'state.pkl')
P2A, ANCHOR, NO_REL = bytes.fromhex('51024e73'), 240, 0xfffffffe
U = 1_000                                   # sats per unit: set per vault from its deposit (vault = 50 units)
LADDER = {10: 2, 5: 2}                      # chains: 2 steps of 10 units, 2 steps of 5 units
FEED_UNITS, FEED_STEPS = 10, 2              # feeder: 2 steps of 10 units into pocket locks
UNITS = sum(d * n for d, n in LADDER.items()) + FEED_UNITS * FEED_STEPS     # 50
MIN_AMOUNT = 30_000                         # smallest vault

DELTA_FEED = 2                              # BIP 68 delay on later feeder steps: the one limit a thief of the pocket
                                            # secrets and the release library faces, so it stays
STEP_VB, POCKET_VB, DEST_VB, SPLIT_VB = 1_180, 1_180, 320, 260
NETS = {'testnet4': ('test', 'https://mempool.space/testnet4/api', 'https://mempool.space/testnet4/tx/'),
        'mainnet': ('main', 'https://mempool.space/api', 'https://mempool.space/tx/'),
        'regtest': ('regtest', None, ''),
        'regtest-esplora': ('regtest', os.environ.get('ESPLORA_URL'), '')}   # self-test of the mempool.space client
POLL = int(os.environ.get('POLL_SECONDS', 30))


# ------------------------------------------------------------------ chain access
class Esplora:
    def __init__(self, base): self.base = base.rstrip('/')
    def _get(self, path, text=True):
        for attempt in range(6):
            try:
                with urllib.request.urlopen(self.base + path, timeout=30) as r:
                    b = r.read(); return b.decode() if text else b
            except urllib.error.HTTPError as e:
                if e.code == 404: return None
                if attempt == 5: raise
            except Exception:
                if attempt == 5: raise
            time.sleep(5 * (attempt + 1))
    def tip(self): return int(self._get('/blocks/tip/height'))
    def status(self, txid):
        s = self._get(f'/tx/{txid}/status')
        if s is None: return None                       # unknown to the network
        s = json.loads(s)
        if s.get('confirmed'): return self.tip() - s['block_height'] + 1
        # mempool.space answers {"confirmed": false} even for a txid it has never seen: ask for the bytes
        return 0 if self._get(f'/tx/{txid}/hex') is not None else None
    def tx_hex(self, txid): return self._get(f'/tx/{txid}/hex')
    def utxos(self, addr): return json.loads(self._get(f'/address/{addr}/utxo') or '[]')
    def outspent(self, txid, vout):
        s = self._get(f'/tx/{txid}/outspend/{vout}')
        return bool(s and json.loads(s).get('spent'))
    def broadcast(self, raw):
        req = urllib.request.Request(self.base + '/tx', data=raw.encode(), method='POST')
        try:
            with urllib.request.urlopen(req, timeout=30) as r: return r.read().decode().strip()
        except urllib.error.HTTPError as e:
            raise RuntimeError(e.read().decode(errors='replace'))
    def feerate(self):
        try:
            f = json.loads(self._get('/v1/fees/recommended')); return max(2, int(f['halfHourFee']))
        except Exception: return 3
    def wait_blocks(self, n, why=''):
        target = self.tip() + n
        log(f'waiting for {n} block(s){" " + why if why else ""} (tip {target - n} -> {target})')
        while self.tip() < target: time.sleep(POLL)
    def poll(self): time.sleep(POLL)


class Regtest:
    """Self-test backend: a throwaway bitcoind regtest node that mines on demand."""
    def __init__(self):
        self.node = check.Node(port=18900, extra=('-txindex=1',))
        self.mine = lambda n=1: self.node.call('generatetoaddress', n, self.node.addr)
    def tip(self): return self.node.call('getblockcount')
    def status(self, txid):
        try: return self.node.call('getrawtransaction', txid, True).get('confirmations', 0)
        except RuntimeError: return None
    def tx_hex(self, txid): return self.node.call('getrawtransaction', txid)
    def utxos(self, addr):
        s = self.node.call('scantxoutset', 'start', [f'addr({addr})'])
        return [dict(txid=u['txid'], vout=u['vout'], value=round(u['amount'] * 1e8), status=dict(confirmed=True))
                for u in s['unspents']]
    def outspent(self, txid, vout): return self.node.call('gettxout', txid, vout) is None
    def broadcast(self, raw): return self.node.call('sendrawtransaction', raw)
    def feerate(self): return 3
    def wait_blocks(self, n, why=''): self.mine(n)
    def poll(self): self.mine(1)


# ------------------------------------------------------------------ helpers
def log(msg):
    line = time.strftime('%H:%M:%S ') + msg
    print(line, flush=True)
    with open(os.path.join(DIR, 'trial.log'), 'a') as f: f.write(line + '\n')

_SAVES = 0
def save(st):
    global _SAVES; _SAVES += 1
    if os.environ.get('VAULT_TEST_SAVECOUNT') and os.path.exists(os.environ['VAULT_TEST_SAVECOUNT']):
        _SAVES = sum(1 for _ in open(os.environ['VAULT_TEST_SAVECOUNT'])) + 1     # test hook: count across commands
    crash = os.environ.get('VAULT_TEST_CRASH_SAVE')            # test hook 'N:before' or 'N:after'
    if crash and crash == f'{_SAVES}:before': os._exit(9)
    tmp = STATE + '.tmp'
    with open(tmp, 'wb') as f: pickle.dump(st, f); f.flush(); os.fsync(f.fileno())
    os.chmod(tmp, 0o600); os.replace(tmp, STATE)
    if crash and crash == f'{_SAVES}:after': os._exit(9)
    if os.environ.get('VAULT_TEST_SAVECOUNT'):
        with open(os.environ['VAULT_TEST_SAVECOUNT'], 'a') as f: f.write('1\n')

def load():
    global U
    st = _load()
    if st.get('U'): U = st['U']
    if 'room' not in st: st['room'] = st.get('nonce', 0)        # state from an older kit
    st.setdefault('requests', [15_000, 7_000, 18_000, 10_000] if st.get('chains') and 'U' not in st else [])   # state from the older kit
    return st

def _load():
    with open(STATE, 'rb') as f: return pickle.load(f)

def wsh(script): return b'\x00\x20' + hashlib.sha256(script).digest()

def keypair():
    k = 1 + secrets.randbelow(ecc.N - 1); return k, ecc.compress(ecc.mul(k))

def multisig(m, pubs): return num(m) + b''.join(push(p) for p in pubs) + num(len(pubs)) + b'\xae'

def grind(lock, tx, amount, sequence, out_index, max_steps=8192):
    sol, tries, secs, steps = search_fixed_sequence(lock, tx, amount, sequence, out_index, tx.outputs[out_index][0],
                                                    max_steps=max_steps, log=lambda m: log(m.strip()))
    if sol is None: raise SystemExit('no spend found in the search range')
    tx.inputs[0].witness = lock.witness(tx, amount, sol)
    if os.environ.get('VAULT_TEST_SIGLOG'):                    # test hook: one line per one-time signature
        with open(os.environ['VAULT_TEST_SIGLOG'], 'a') as f: f.write(wsh(lock.script).hex() + ' ' + tx.txid() + ' ' + hashlib.sha256(tx.serialize()).hexdigest() + '\n')
    return tries, secs, steps

def consensus_ok(raw, spk, value): return check.consensus_output(raw, spk, value) is True


# ------------------------------------------------------------------ plan
def cmd_plan(a, be=None):
    if os.path.exists(STATE): sys.exit(f'{STATE} exists: one trial per folder (move it away to start again)')
    net, _, _ = NETS[a.network]
    if a.network == 'mainnet':
        if not a.i_accept_the_risk: sys.exit('mainnet needs --i-accept-the-risk: unaudited code, test amounts only')
        if a.level != 80: sys.exit('mainnet takes level 80 only: 64 and 72 are test levels, and 88 has not run in a complete vault')
        rec = os.path.join(os.path.dirname(DIR), 'testnet4-receipt.json')
        if not os.path.exists(rec) and not a.skip_rehearsal:
            sys.exit('mainnet needs a finished testnet4 rehearsal (testnet4-receipt.json next to this folder)')
    os.makedirs(DIR, exist_ok=True); os.chmod(DIR, 0o700)
    ret_key = None
    if a.return_address == 'auto':
        if a.network == 'mainnet': sys.exit('on mainnet the return address must be one of yours')
        ret_key, ret_pub = keypair(); a.return_address = segwit_address(net, 0, hash160(ret_pub))
    script_of_address(a.return_address, net)                     # refuses an address of another network
    be = be or backend(a.network)
    fr = a.feerate or be.feerate()
    F, Fp, Fd = fr * STEP_VB, fr * POCKET_VB, 0
    level = a.level
    dep_key, dep_pub = keypair()
    reqs = [int(x) for x in a.withdrawals.split(',')] if getattr(a, 'withdrawals', None) else []
    st = dict(network=a.network, ret=a.return_address, ret_key=ret_key, feerate=fr, F=F, Fp=Fp, Fd=Fd, level=level,
              protected=False, room=256 if level <= 80 else 8192, split_fee=fr * SPLIT_VB, chains=None, U=None,
              dep_key=dep_key, dep_pub=dep_pub, stage='await_deposit', requests=reqs,
              txs={}, events=[], req_i=0, W=0, pocket=[], keys_destroyed=None)
    st['dep_addr'] = segwit_address(net, 0, hash160(dep_pub))
    hi = UNITS * (50_000_000 if level <= 80 else 15_000_000_000) // 20   # per-lock cap: 0.5 BTC at level 80, 150 BTC at 88
    lo = deposit_for(st, MIN_AMOUNT // UNITS)
    if getattr(a, 'amount', None):                              # optional: fix the size now
        if not MIN_AMOUNT <= a.amount <= hi: sys.exit(f'--amount must be between {MIN_AMOUNT:,} and {hi:,} sats')
        size_vault(st, a.amount // UNITS); st['deposit'] = deposit_for(st, st['U'])
        save(st)
        log(f'planned on {a.network} at {fr} sat/vB, level {level}: send at least {st["deposit"]:,} sats '
            f'({st["deposit"] / 1e8:.8f} BTC) to {st["dep_addr"]}')
    else:                                                       # default: the vault is sized from what arrives
        st['deposit'] = None; st['max_deposit'] = deposit_for(st, hi // UNITS); save(st)
        log(f'planned on {a.network} at {fr} sat/vB, level {level}: send ONE deposit of any amount from {lo:,} '
            f'to {st["max_deposit"]:,} sats to {st["dep_addr"]}; the vault is built from what arrives')
    log(f'payouts go to {a.return_address}; withdraw later with: withdraw AMOUNT')


def ch_room(st): return max(ch['n'] for ch in st['chains']) * st['room']   # most a last step's anchor can hold

def pocket_room(st): return max(4_000, st.get('room', 0))     # fee-step room a pocket payment keeps

def size_vault(st, unit):
    """Build the chain plan for a vault of UNITS units of `unit` sats: the structure validated on mainnet, scaled."""
    global U
    F, Fp, Fd = st['F'], st['Fp'], st['Fd']
    budget = 3 * (Fp + ANCHOR) + pocket_room(st)                # pocket payments one feed may fund, plus fee-step room
    chains = []
    for d, n in sorted(LADDER.items(), reverse=True):
        chains.append(dict(kind='ladder', d=d, n=n, out=d * unit + Fd))  # pays the owner address directly
    chains.append(dict(kind='feeder', d=FEED_UNITS, n=FEED_STEPS, out=FEED_UNITS * unit + budget))
    for ch in chains:
        ch['value'] = ch['n'] * (ch['out'] + F + ANCHOR + st['room'])   # fee-step room for every step of the chain
        assert ch['n'] * ch['d'] * unit <= 50_000_000 or st['level'] >= 88, 'above the 0.5 BTC cap for 80.09 bits'
    st['chains'], st['U'], U = chains, unit, unit
    st['nxt'] = {i: 0 for i in range(len(chains))}

def deposit_for(st, unit):
    t = dict(st); size_vault(t, unit)
    return sum(ch['value'] for ch in t['chains']) + st['split_fee']


def backend(network):
    return Regtest() if network == 'regtest' else Esplora(NETS[network][1])


# ------------------------------------------------------------------ run
def reachable(st, tx):
    """Pre-broadcast check: every output of tx must be spendable by something this vault still holds, with its fee
    covered. Chain outputs need a stored, consensus-valid next step; pocket outputs need a saved secret and room for a
    payment fee. Returns a list of problems; empty means the transaction strands nothing."""
    net = NETS[st['network']][0]
    safe = {script_of_address(st['ret'], net), P2A} | {d['spk'] for ch in st['chains'] for d in ch.get('dests', [])}
    nxt = {}                                                     # outpoint -> stored pre-signed step that spends it
    for ch in st['chains']:
        for r in ch.get('txs', []): nxt[r['tx'].inputs[0].outpoint()] = r
    pocket = {wsh(l.script) for ch in st['chains'] for l in ch.get('pockets', []) if l is not None}
    pocket |= {wsh(u['new_lock'].script) for u in st['pocket'] if u.get('new_lock') is not None}
    pocket |= {wsh(u['lock'].script) for u in st['pocket'] if u.get('lock') is not None}
    txid, bad = tx.txid(), []
    for k, (value, spk) in enumerate(tx.outputs):
        op = bytes.fromhex(txid)[::-1] + struct.pack('<I', k)
        if spk in safe: continue
        if op in nxt:
            r = nxt[op]
            if r['amount'] != value or not consensus_ok(r['tx'].serialize().hex(), spk, value):
                bad.append(f'output {k}: stored next step does not verify against it')
            continue
        if spk in pocket:
            if value < st['Fp'] + ANCHOR + pocket_room(st): bad.append(f'output {k}: pocket lock of {value:,} sats cannot pay its own fee')
            continue
        bad.append(f'output {k} ({value:,} sats): no stored step and no saved secret can spend it')
    return bad

def publish(st, be, name, tx):
    """Broadcast stored bytes once; later calls re-broadcast the same bytes if the network lost them."""
    raw = tx.serialize().hex(); txid = tx.txid()
    problems = reachable(st, tx)
    if problems:                                                 # refuse to strand funds: nothing is broadcast
        sys.exit(f'{name} NOT broadcast, it would strand funds: ' + '; '.join(problems))
    st['txs'][name] = dict(txid=txid, raw=raw)
    save(st)
    while be.status(txid) is None:
        try: be.broadcast(raw); log(f'broadcast {name}: {txid}'); break
        except RuntimeError as e:
            if 'already' in str(e).lower() or 'txn-mempool-conflict' in str(e): break
            if not any(w in str(e) for w in ('TRUC-violation', 'missing-inputs', 'missingorspent', 'non-BIP68-final')): raise
            log(f'{name} refused for now ({str(e)[:80]}): a parent lost its confirmation; re-sending stored parents')
            for k, t in st['txs'].items():                      # same bytes again, never a new signature
                if k != name and be.status(t['txid']) is None:
                    try: be.broadcast(t['raw'])
                    except RuntimeError: pass
            be.poll()
    return txid

def wait_parent(st, be, txid, n=1):
    name = next((k for k, t in st['txs'].items() if t['txid'] == txid), None)
    if name: return wait_conf(st, be, name, n)
    while (be.status(txid) or 0) < n: be.poll()

def wait_all(st, be):
    for name in list(st['txs']): wait_conf(st, be, name, 1)     # every stored transaction confirmed at least once

def wait_conf(st, be, name, n=1):
    txid = st['txs'][name]['txid']
    while True:
        c = be.status(txid)
        if c is None:                                           # lost (reorg or eviction): same bytes again
            log(f'{name} unknown to the network: re-broadcasting the stored bytes')
            try: be.broadcast(st['txs'][name]['raw'])
            except RuntimeError as e: log(f'  re-broadcast refused: {e}')
        elif c >= n: return c
        be.poll()

def cmd_run(a, be=None):
    global SKIP_UNPAYABLE; SKIP_UNPAYABLE = bool(getattr(a, 'skip_unpayable', False))
    st = load(); be = be or backend(st['network'])
    net = NETS[st['network']][0]
    if st['stage'] == 'refunded': log(f'this vault was refunded before sealing: {st["txs"]["refund"]["txid"]}'); return
    if st['stage'] == 'await_deposit':
        if st['network'] == 'regtest':
            parts = int(os.environ.get('SELFTEST_DEPOSITS', 1))         # several small deposits, as from faucets
            amt = st['deposit'] or int(os.environ.get('SELFTEST_DEPOSIT', 123_457))     # any amount: sized on arrival
            for _ in range(parts): be.node.call('sendtoaddress', st['dep_addr'], round(amt / parts + 500) / 1e8)
            be.mine(1)
        log(f'waiting for ' + (f'{st["deposit"]:,} sats' if st['deposit'] else 'one deposit of any amount') + f' at {st["dep_addr"]}')
        while True:
            need = 6 if st['network'] == 'mainnet' else 1         # the deposit itself must be buried before the split is signed
            us = [u for u in be.utxos(st['dep_addr']) if u['status'].get('confirmed') and (be.status(u['txid']) or 0) >= need]
            got = sum(u['value'] for u in us)
            want = st['deposit'] or deposit_for(st, MIN_AMOUNT // UNITS)
            if us: log(f'{got:,} of {want:,} sats confirmed so far, in {len(us)} deposit(s)')
            if got >= want: break
            be.poll()
        if st['deposit'] is None:                               # size the vault from what arrived (capped)
            c = deposit_for(st, 0)                              # deposit = UNITS * unit + c
            unit = (min(got, st['max_deposit']) - c) // UNITS
            size_vault(st, unit); st['deposit'] = deposit_for(st, unit)
            log(f'vault sized from the deposit: {UNITS} units of {unit:,} sats = {UNITS * unit:,} sats to withdraw')
        st['funds'] = [(u['txid'], u['vout'], u['value']) for u in us]; st['stage'] = 'split'; save(st)
        log(f'deposits found: {got:,} sats in {len(us)} output(s)')

    if st['stage'] == 'split':
        funds = st.get('funds') or [st['fund']]
        fval = sum(v for _, _, v in funds)
        for ch in st['chains']:
            ch['locks'] = ch.get('locks') or [_p2wsh_lock(st['level']) for _ in range(ch['n'])]
            if ch['kind'] == 'ladder':                         # ladder steps pay the owner's address directly
                ch['dests'] = ch.get('dests') or [dict(script=None, spk=script_of_address(st['ret'], net), R=[], O=[], H=[])
                                                  for _ in range(ch['n'])]
            else: ch['pockets'] = ch.get('pockets') or [_p2wsh_lock(st['level']) for _ in range(ch['n'])]
        save(st)
        split = Tx(2, 0)
        for t, v, _ in funds: split.inputs.append(Input(t, v, NO_REL))
        for ch in st['chains']: split.outputs.append((ch['value'], wsh(ch['locks'][0].script)))
        extra = fval - st['deposit'] - st['feerate'] * 68 * (len(funds) - 1)    # each extra input pays its own fee
        if extra > 1_000: split.outputs.append((extra, script_of_address(st['ret'], net)))
        dep_spk = b'\x00\x14' + hash160(st['dep_pub'])
        code = b'\x76\xa9\x14' + hash160(st['dep_pub']) + b'\x88\xac'
        for k, (_, _, v) in enumerate(funds):
            z = split.bip143_digest(k, code, v)
            split.inputs[k].witness = [ecc.der(*ecc.sign(st['dep_key'], z)), st['dep_pub']]
        raw = split.serialize().hex()
        if not all(check.consensus_output(raw, dep_spk, v, k) is True for k, (_, _, v) in enumerate(funds)):
            sys.exit('split signature refused by the consensus library')
        # wallets without crossover
        locks = [l.script for ch in st['chains'] for l in ch['locks']] + [p.script for ch in st['chains'] for p in ch.get('pockets', [])]
        dests = [d['script'] for ch in st['chains'] for d in ch.get('dests', []) if d['script'] is not None]
        keys = [p for ch in st['chains'] for d in ch.get('dests', []) for _, p in d['R'] + d['O'] + d['H']]
        assert len(set(locks)) == len(locks) and len(set(dests)) == len(dests) and len(set(keys)) == len(keys)
        assert not (set(map(wsh, locks)) & set(map(wsh, dests)))
        log(f'no crossover: {len(locks)} lock scripts, {len(dests)} destination scripts, {len(keys)} keys, all unique')
        st['txs']['split'] = dict(txid=split.txid(), raw=raw)      # signed and stored, NOT broadcast yet
        st['stage'] = 'sign'; save(st)
        log(f'split signed and stored, not broadcast: {split.txid()}')

    if st['stage'] == 'sign':
        # The split is SegWit, so its txid is final; a reorg cannot change it and the stored bytes can always be sent
        # again. The chain keys are therefore destroyed as soon as every release is signed and validated, before the
        # split is broadcast: they live only for the signing time. Only the deposit key could invalidate the library
        # (by spending the deposit elsewhere), and it is kept until the split confirms.
        sign_all(st, be)
        for ch in st['chains']: ch['locks'] = None              # chain secrets destroyed
        st['keys_destroyed'] = time.strftime('%Y-%m-%d %H:%M:%S %Z'); st['stage'] = 'publish_split'; save(st)
        log(f'chain secrets DESTROYED at {st["keys_destroyed"]}, right after signing and validation, before the split '
            f'was broadcast; release library in 3 copies (put them in 3 separate places)')

    if st['stage'] in ('publish_split', 'split_conf'):          # split_conf: state files from the older kit
        split = parse_tx(bytes.fromhex(st['txs']['split']['raw']))
        publish(st, be, 'split', split)
        c = wait_conf(st, be, 'split', 1)                       # releases are TRUC children: they need it confirmed
        st['dep_key'] = None; save(st)
        log(f'split confirmed ({c} confirmation); deposit key deleted')
        late = [u for u in be.utxos(st['dep_addr'])]
        if late: log(f'WARNING late deposit at the used address, not signed over: {late}')
        if st['stage'] == 'split_conf' and not st.get('keys_destroyed'):
            for ch in st['chains']: ch['locks'] = None
            st['keys_destroyed'] = time.strftime('%Y-%m-%d %H:%M:%S %Z')
        st['stage'] = 'withdraw'; save(st)

    if st['stage'] == 'withdraw':
        if not withdraw(st, be, net):
            wait_all(st, be)
            log(f'vault sealed and ready: {left_units(st) * U:,} sats left to withdraw (+{st["W"] * U:,} credit), '
                f'in steps of {U:,} sats. Next: withdraw AMOUNT, or close')
            return
        st['stage'] = 'destinations'; save(st)

    if st['stage'] == 'destinations': st['stage'] = 'done'; save(st)

    if st['stage'] == 'done':
        finish(st, be)


def sign_all(st, be):
    """Grind and sign every chain release offline, validate the library and write it out. Keys stay."""
    if st.get('validated'): return
    split_txid = st['txs']['split']['txid']
    for ci, ch in enumerate(st['chains']):
        ch.setdefault('txs', [])
        if len(ch['txs']) == ch['n']: continue
        prev = (split_txid, ci, ch['value'])
        for t in ch['txs']:                                       # resume after the steps already signed
            prev = (t['tx'].txid(), 1, t['tx'].outputs[1][0])
        for i, lock in enumerate(ch['locks']):
            if i < len(ch['txs']): continue
            last = i == ch['n'] - 1
            tx = Tx(3, 0); tx.inputs.append(Input(prev[0], prev[1]))
            out_spk = ch['dests'][i]['spk'] if ch['kind'] == 'ladder' else wsh(ch['pockets'][i].script)
            tx.outputs.append((ch['out'], out_spk))
            if not last: tx.outputs.append((prev[2] - ch['out'] - st['F'] - ANCHOR, wsh(ch['locks'][i + 1].script)))
            nb = st['room']
            tx.outputs.append((prev[2] - ch['out'] - st['F'] if last else ANCHOR, P2A))   # last: the anchor holds the room left
            seq = DELTA_FEED if (ch['kind'] == 'feeder' and i > 0) else NO_REL   # BIP 68 only where it is needed
            if last:                                              # payment stays exact; never below the 240-sat anchor
                tries, secs, steps = grind(lock, tx, prev[2], seq, 1, max_steps=tx.outputs[1][0] - ANCHOR + 1)
            else: tries, secs, steps = grind(lock, tx, prev[2], seq, 1, max_steps=nb)   # at most `room` per step
            log(f'signed {ch["kind"]} {ch["d"]} step {i + 1}: {tries:,} tries, {secs:.0f} s, fee step {steps}')
            ch['txs'].append(dict(tx=tx, amount=prev[2], lock_spk=wsh(lock.script)))
            save(st)                                              # each signature is kept as soon as it exists
            if not last: prev = (tx.txid(), 1, tx.outputs[1][0])
    # validator: consensus library on every release, one release per lock, outputs only to known scripts
    known = {d['spk'] for ch in st['chains'] for d in ch.get('dests', [])} | \
            {wsh(p.script) for ch in st['chains'] for p in ch.get('pockets', [])} | \
            {wsh(l.script) for ch in st['chains'] for l in ch['locks']} | {P2A}
    rel = [r for ch in st['chains'] for r in ch['txs']]
    ok = all(consensus_ok(r['tx'].serialize().hex(), r['lock_spk'], r['amount']) for r in rel)
    ok &= len({r['tx'].inputs[0].outpoint() for r in rel}) == len(rel)
    ok &= all(spk in known for r in rel for _, spk in r['tx'].outputs)
    ok &= all(sum(1 for v, s in r['tx'].outputs if s == P2A and ANCHOR <= v <= ANCHOR + ch_room(st)) == 1 for r in rel)
    if not ok: sys.exit('validator refused the library: nothing deleted, nothing broadcast')
    log(f'validator: {len(rel)} releases accepted by the consensus library, one per lock, outputs only to the vault')
    lib = {f'{ch["kind"]}{ch["d"]}': [r['tx'].serialize().hex() for r in ch['txs']] for ch in st['chains']}
    for k in range(1, 4):
        with open(os.path.join(DIR, f'release-library-copy{k}.json'), 'w') as f: json.dump(lib, f, indent=1)
    st['validated'] = True; save(st)


def ladder_counts(st):
    return {ch['d']: ch['n'] - st['nxt'][i] for i, ch in enumerate(st['chains']) if ch['kind'] == 'ladder'}

def sums(counts):
    m = 1
    for d, c in counts.items():
        for _ in range(c): m |= m << d
    return m

def pick(counts, target):
    items = [d for d, c in sorted(counts.items(), reverse=True) for _ in range(c)]
    reach = [1]
    for d in items: reach.append(reach[-1] | (reach[-1] << d))
    used, t = {}, target
    for i in range(len(items) - 1, -1, -1):
        if (reach[i] >> t) & 1: continue
        used[items[i]] = used.get(items[i], 0) + 1; t -= items[i]
    return used

def release(st, be, ci, k):
    ch = st['chains'][ci]
    for _ in range(k):
        i = st['nxt'][ci]; tx = ch['txs'][i]['tx']; name = f'{ch["kind"]}{ch["d"]}-step{i + 1}'
        while True:
            if i > 0: wait_conf(st, be, f'{ch["kind"]}{ch["d"]}-step{i}', tx.inputs[0].sequence if tx.inputs[0].sequence != NO_REL else 1)
            try: publish(st, be, name, tx); break
            except RuntimeError as e:                           # parent lost its confirmation in a reorg: wait again
                if not any(w in str(e) for w in ('TRUC-violation', 'missing-inputs', 'missingorspent', 'non-BIP68-final')): raise
                log(f'{name} refused for now ({str(e)[:90]}); its parent was reorganized out: waiting again'); be.poll()
        st['nxt'][ci] += 1                                       # no wait here: other chains go out in the same block
        if ch['kind'] == 'feeder':
            st['pocket'].append(dict(lock=ch['pockets'][i], txid=tx.txid(), vout=0, value=tx.outputs[0][0], units=ch['d'],
                                     status='Available'))
            ch['pockets'][i] = None                              # one copy of each pocket secret, erased after its signature
        save(st)

def pocket_units(u, st): return u['units']        # unit balance, kept apart from the fee budget in sats

def pocket_pay(st, be, net, r):
    done = next((u for u in st['pocket'] if u['status'] == 'Committed'), None)
    if done is not None:                                        # crash after the one signature: publish the same bytes
        name = done.get('pay') or next(k for k in st['txs'] if k.startswith('pocket-pay')
                                       and parse_tx(bytes.fromhex(st['txs'][k]['raw'])).inputs[0].txid == done['txid'])
        u, tx, new = done, parse_tx(bytes.fromhex(st['txs'][name]['raw'])), done.get('new_lock')
        left = u['units'] - r
        if left > 0 and new is None:
            log(f'{name}: LOSS - this run started on a kit version that did not save the change lock before signing; '
                f'{tx.outputs[1][0]:,} sats of change go to a lock whose secret is gone')
            st['events'].append(f'{name}: change of {tx.outputs[1][0]:,} sats lost (kit bug, fixed)'); left = 0
        log(f'{name}: resuming the committed payment with its stored bytes, no new signature')
    else:
        held = next((u for u in st['pocket'] if u['status'] == 'Reserved' and u.get('lock')), None)
        if held is not None:                                    # crash between reserve and commit: nothing left the process,
            u, name, new = held, held['pay'], held.get('new_lock')   # and the search is deterministic, so signing again
            left = u['units'] - r                                     # rebuilds the very same bytes
            log(f'{name}: resuming a reserved payment; the same template gives the same signature')
            wait_parent(st, be, u['txid'])
        else:
            avail = [u for u in st['pocket'] if u['status'] == 'Available' and pocket_can_pay(st, u, r)]
            u = min(avail, key=lambda u: u['value'])            # same choice as decide() simulated
            wait_parent(st, be, u['txid'])                      # TRUC: a child over 1,000 vB needs a confirmed parent
            name = f'pocket-pay-{len([k for k in st["txs"] if k.startswith("pocket-pay")]) + 1}'
            left = u['units'] - r
            new = _p2wsh_lock(st['level']) if left > 0 else None
            u['status'] = 'Reserved'; u['pay'] = name; u['new_lock'] = new; save(st)   # reserve, and keep the change lock, before sign
        tx = Tx(3, 0); tx.inputs.append(Input(u['txid'], u['vout']))
        tx.outputs.append((r * U, script_of_address(st['ret'], net)))
        change = u['value'] - r * U - st['Fp'] - ANCHOR
        if left > 0:                                            # units left: change to a fresh pocket lock
            if change < left * U + st['Fp'] + ANCHOR + pocket_room(st): sys.exit('pocket fee budget too small: planning error')
            tx.outputs.append((change, wsh(new.script)))
        elif change >= pocket_room(st):                                   # only fee budget left: back to the owner
            tx.outputs.append((change, script_of_address(st['ret'], net)))
        else:
            sys.exit('pocket fee budget too small for an exact payment: planning error')
        tx.outputs.append((ANCHOR, P2A))
        grind(u['lock'], tx, u['value'], NO_REL, 1, max_steps=pocket_room(st))   # the fee nonce moves the change, never the payment
        if not consensus_ok(tx.serialize().hex(), wsh(u['lock'].script), u['value']): sys.exit('pocket payment refused')
        st['txs'][name] = dict(txid=tx.txid(), raw=tx.serialize().hex())
        u['lock'] = None; u['status'] = 'Committed'; save(st)  # bytes stored and pocket secret gone in one save
        if os.environ.get('VAULT_TEST_CRASH_AFTER_COMMIT') == name: os._exit(9)   # test hook: crash before broadcast
    publish(st, be, name, tx); wait_conf(st, be, name, 1)
    u['status'] = 'Released'
    if new: st['pocket'].append(dict(lock=new, txid=tx.txid(), vout=1, value=tx.outputs[1][0], units=left, status='Available'))
    st['events'].append(f'{name}: paid exactly {r * U:,} sats to the return address')
    st['act_done'] = True; save(st)                             # payment and 'action done' in one save: never paid twice

SKIP_UNPAYABLE = False

def left_units(st):
    """Units the vault can still pay out: ladder steps not yet released, feeder steps not yet fed, pocket units."""
    feeder = next(i for i, ch in enumerate(st['chains']) if ch['kind'] == 'feeder')
    pk = sum(pocket_units(u, st) for u in st['pocket'] if u['status'] in ('Available', 'Reserved', 'Committed'))
    return sum(d * c for d, c in ladder_counts(st).items()) + FEED_UNITS * (FEED_STEPS - st['nxt'][feeder]) + pk

def pocket_can_pay(st, u, r):
    left = u['units'] - r; change = u['value'] - r * U - st['Fp'] - ANCHOR
    return left >= 0 and (change >= left * U + st['Fp'] + ANCHOR + pocket_room(st) if left > 0 else change >= pocket_room(st))

def pocket_plan(st, pockets, feeds_left, fresh, r):
    """Pay r units from the pocket, simulating pocket_pay's own choices: fewest feeds first, then payments of as
    many units as one pocket output can give. Returns (feeds, [payment sizes]) or None."""
    for feeds in range(0, feeds_left + 1):
        ps = [dict(units=u['units'], value=u['value']) for u in pockets] + [dict(fresh) for _ in range(feeds)]
        pays, left = [], r
        while left and len(pays) < 6:
            k = max((min(left, p['units']) for p in ps if pocket_can_pay(st, p, min(left, p['units']))), default=0)
            if not k: break
            p = min((p for p in ps if pocket_can_pay(st, p, k)), key=lambda p: p['value'])
            p['value'] -= k * U + st['Fp'] + ANCHOR; p['units'] -= k
            if not p['units']: ps.remove(p)
            pays.append(k); left -= k
        if not left: return feeds, pays
    return None

def decide(st, a):
    """Actions for a withdrawal of a units, or None if the vault cannot pay it. Exact when possible: ladder steps,
    plus the remainder from the pocket. Otherwise the ladder pays a little more, and the extra (W) is credited to
    the next withdrawal; it goes to the same owner address, so nothing stays in the vault. Returns (actions, new W)."""
    if a == 'close':
        acts = [('ladder', i, c) for i, ch in enumerate(st['chains']) if ch['kind'] == 'ladder'
                for c in [ch['n'] - st['nxt'][i]] if c]
        acts += [('feed', i, ch['n'] - st['nxt'][i]) for i, ch in enumerate(st['chains'])
                 if ch['kind'] == 'feeder' and ch['n'] > st['nxt'][i]]
        return acts + [('note', 'close: every remaining step released to the owner address; pocket returned')], 0
    need = a - st['W']
    if need <= 0: return [('note', f'withdrawal {a}: paid from earlier overshoot')], st['W'] - a
    if need > left_units(st): return None
    feeder = next(i for i, ch in enumerate(st['chains']) if ch['kind'] == 'feeder')
    by_d = {ch['d']: i for i, ch in enumerate(st['chains']) if ch['kind'] == 'ladder'}
    counts = ladder_counts(st); m = sums(counts)
    pockets = [u for u in st['pocket'] if u['status'] == 'Available']
    feeds_left = FEED_STEPS - st['nxt'][feeder]
    fresh = dict(units=FEED_UNITS, value=st['chains'][feeder]['out'])
    lad = lambda L: [('ladder', by_d[d], k) for d, k in (pick(counts, L).items() if L else [])]
    if (m >> need) & 1:
        return lad(need) + [('note', f'withdrawal {a}: exact from the ladder')], 0
    for L in range(need - 1, -1, -1):                           # most from the ladder, the exact rest from the pocket
        if not (m >> L) & 1: continue
        plan = pocket_plan(st, pockets, feeds_left, fresh, need - L)
        if plan is not None:
            return lad(L) + [('feed', feeder, plan[0])] * bool(plan[0]) + [('pay', r) for r in plan[1]] + \
                   [('note', f'withdrawal {a}: {L} units from the ladder + {need - L} exact from the pocket')], 0
    S = next((S for S in range(need + 1, sum(d * c for d, c in counts.items()) + 1) if (m >> S) & 1), None)
    if S is not None:                                           # not exact: the ladder pays S >= need, extra credited
        return lad(S) + [('note', f'withdrawal {a}: {S} units from the ladder ({S - need} more than asked, '
                                  f'credited to the next withdrawal)')], S - need
    return None

def withdraw(st, be, net):
    while st['req_i'] < len(st['requests']):
        q = st['requests'][st['req_i']]
        a = q if q == 'close' else q // U
        if not st.get('actions'):                               # decide once, save, then execute
            log(f'withdrawal {st["req_i"] + 1}: ' + ('close' if q == 'close' else f'{a} units ({a * U:,} sats)'))
            d = decide(st, a)
            if d is None:
                if not SKIP_UNPAYABLE: sys.exit('this withdrawal cannot be paid: planning error')
                log(f'withdrawal {st["req_i"] + 1} SKIPPED by the owner (--skip-unpayable): the vault cannot pay it')
                st['events'].append(f'withdrawal {a}: skipped, not payable from what is left'); st['req_i'] += 1; save(st); continue
            st['actions'], st['W'], st['act_i'] = d[0], d[1], 0; save(st)
        while st['act_i'] < len(st['actions']):
            act = st['actions'][st['act_i']]
            if act[0] in ('ladder', 'feed'):                    # absolute target saved first: a resume never releases extra steps
                if st.get('act_target') is None: st['act_target'] = st['nxt'][act[1]] + act[2]; save(st)
                release(st, be, act[1], st['act_target'] - st['nxt'][act[1]])
            elif act[0] == 'pay':
                if not st.get('act_done'): pocket_pay(st, be, net, act[1])
            elif not st.get('act_done'):
                st['events'].append(act[1])
            st['act_i'] += 1; st['act_target'] = None; st['act_done'] = False; save(st)
        st['req_i'] += 1; st['actions'] = None; save(st)
    return 'close' in st['requests'] or left_units(st) == 0

def finish(st, be):
    if any((u['status'] in ('Available', 'Reserved') and u.get('lock')) or u['status'] == 'Committed' for u in st['pocket']):
        log('returning what is left in the pocket'); cmd_sweep(None, be); st = load()
    wait_all(st, be)                                            # the receipt lists only confirmed transactions
    receipt = dict(network=st['network'], keys_destroyed=st['keys_destroyed'], level=st['level'],
                   txs={k: v['txid'] for k, v in st['txs'].items()}, events=st['events'])
    out = os.path.join(DIR, f'{st["network"]}-receipt.json')
    with open(out, 'w') as f: json.dump(receipt, f, indent=1)
    shutil.copy(out, os.path.join(os.path.dirname(DIR), f'{st["network"]}-receipt.json'))
    log(f'DONE: receipt in {out}')
    cmd_status(None)


def cmd_withdraw(a):
    st = load()
    if st['stage'] != 'withdraw' or st['req_i'] < len(st['requests']):
        sys.exit('the vault is not ready for a new withdrawal: finish with "run" first (it resumes where it stopped)')
    k = max(1, round(a.amount / U)); amt = k * U                # the vault pays in steps of its unit: nearest step
    if amt != a.amount: log(f'{a.amount:,} sats rounded to the nearest step of this vault: {amt:,} sats ({k} x {U:,})')
    if decide(st, k) is None:
        sys.exit(f'cannot pay {amt:,} sats: {(left_units(st) + st["W"]) * U:,} sats are left (use close to take everything)')
    st['requests'].append(amt); save(st); cmd_run(a)

def cmd_close(a):
    st = load()
    if st['stage'] != 'withdraw' or st['req_i'] < len(st['requests']):
        sys.exit('the vault is not ready: finish with "run" first (it resumes where it stopped)')
    st['requests'].append('close'); save(st); cmd_run(a)


def cmd_status(_):
    st = load(); link = NETS[st['network']][2]
    print(f'network {st["network"]}, stage {st["stage"]}, level {st["level"]}, deposit {st["deposit"] or 0:,} sats to {st["dep_addr"]}')
    if st.get('chains') and st['stage'] == 'withdraw':
        print(f'left to withdraw: {left_units(st) * U:,} sats (+{st["W"] * U:,} credit), in steps of {U:,} sats')
    print(f'chain secrets destroyed: {st["keys_destroyed"] or "not yet"}')
    print(f'withdrawals asked: {len(st.get("requests", []))}')
    for k, v in st['txs'].items(): print(f'  {k:28s} {link}{v["txid"]}')
    for e in st['events']: print('  -', e)


def cmd_refund(a, be=None):
    """Sealing failed or was abandoned before the split went out: send the deposit back with the deposit key."""
    st = load(); be = be or backend(st['network']); net = NETS[st['network']][0]
    if st['stage'] not in ('await_deposit', 'split', 'sign') or not st.get('dep_key'):
        sys.exit('refund only works before the split is broadcast; after that use close')
    us = [u for u in be.utxos(st['dep_addr']) if u.get('status', {}).get('confirmed', True)]
    if not us: sys.exit('nothing confirmed at the deposit address')
    tx = Tx(2, 0)
    for u in us: tx.inputs.append(Input(u['txid'], u['vout'], NO_REL))
    total = sum(u['value'] for u in us); fee = st['feerate'] * (11 + 68 * len(us) + 43)
    tx.outputs.append((total - fee, script_of_address(st['ret'], net)))
    code = b'\x76\xa9\x14' + hash160(st['dep_pub']) + b'\x88\xac'
    for k, u in enumerate(us):
        tx.inputs[k].witness = [ecc.der(*ecc.sign(st['dep_key'], tx.bip143_digest(k, code, u['value']))), st['dep_pub']]
    raw = tx.serialize().hex()
    st['stage'] = 'refunded'; st['txs']['refund'] = dict(txid=tx.txid(), raw=raw); save(st)   # the split must never go out now
    be.broadcast(raw); log(f'refund broadcast: {total - fee:,} sats to {st["ret"]}: {tx.txid()}')

def cmd_sweep(a, be=None):
    st = load(); be = be or backend(st['network']); net = NETS[st['network']][0]
    for u in st['pocket']:
        name = f'pocket-sweep-{u["txid"][:8]}'
        if u['status'] == 'Committed' and name in st['txs']:      # crash after the one signature: same bytes again
            tx = parse_tx(bytes.fromhex(st['txs'][name]['raw'])); log(f'{name}: resuming with its stored bytes')
            publish(st, be, name, tx); wait_conf(st, be, name, 1)
            u['status'] = 'Released'; st['events'].append(f'{name}: pocket remainder returned'); save(st); continue
        if u['status'] not in ('Available', 'Reserved') or not u.get('lock'): continue   # Reserved: re-sign gives the same bytes
        if be.outspent(u['txid'], u['vout']): continue
        wait_parent(st, be, u['txid'])
        tx = Tx(3, 0); tx.inputs.append(Input(u['txid'], u['vout']))
        tx.outputs.append((u['value'] - st['Fp'] - ANCHOR, script_of_address(st['ret'], net))); tx.outputs.append((ANCHOR, P2A))
        u['status'] = 'Reserved'; save(st)
        grind(u['lock'], tx, u['value'], NO_REL, 0)
        st['txs'][name] = dict(txid=tx.txid(), raw=tx.serialize().hex())
        u['lock'] = None; u['status'] = 'Committed'; save(st)  # bytes stored and secret gone in one save
        if os.environ.get('VAULT_TEST_CRASH_AFTER_COMMIT') == name: os._exit(9)
        publish(st, be, name, tx); wait_conf(st, be, name, 1)
        u['status'] = 'Released'; st['events'].append(f'{name}: pocket remainder returned'); save(st)
    log('sweep finished')


def cmd_selftest(a):
    """Plan and run the whole trial on a local regtest node, then check the accounts."""
    if os.path.exists(DIR): shutil.rmtree(DIR)
    os.makedirs(DIR)
    be = Regtest()
    try:
        a.network, a.return_address = 'regtest', be.node.call('getnewaddress')
        a.feerate, a.i_accept_the_risk, a.skip_rehearsal = 3, True, True
        a.amount, a.withdrawals = None, None
        cmd_plan(a, be); cmd_run(a, be)                         # deposit, size, sign, destroy keys, publish split
        st = load(); left = left_units(st) * U
        ws = [int(x) for x in os.environ.get('SELFTEST_WITHDRAWALS', f'{left * 3 // 10 // U * U},{U * 7},{left * 36 // 100 // U * U}').split(',')]
        for w in ws:
            log(f'SELFTEST: withdraw {w:,}'); st = load(); st['requests'].append(w); save(st); cmd_run(a, be)
        log('SELFTEST: close'); st = load(); st['requests'].append('close'); save(st); cmd_run(a, be)
        st = load()
        got = sum(round(u['value']) for u in be.utxos(a.return_address))
        fees = st['deposit'] - got
        log(f'SELFTEST: deposit {st["deposit"]:,} sats, returned {got:,} sats to the return address, '
            f'{fees:,} sats in fees and anchors ({fees / st["deposit"]:.1%})')
        log(f'SELFTEST: {len(st["txs"])} transactions confirmed; chain secrets destroyed {st["keys_destroyed"]}')
    finally:
        be.node.stop()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--dir', default='trial', help='folder for this trial (default: ./trial)')
    s = p.add_subparsers(dest='cmd', required=True)
    nets = ['testnet4', 'mainnet'] + (['regtest-esplora'] if os.environ.get('ESPLORA_URL') else [])
    q = s.add_parser('plan'); q.add_argument('--network', choices=nets, default='testnet4')
    q.add_argument('--return', dest='return_address', required=True); q.add_argument('--feerate', type=int)
    q.add_argument('--level', type=int, default=80, choices=[64, 72, 80, 88])
    q.add_argument('--i-accept-the-risk', action='store_true'); q.add_argument('--skip-rehearsal', action='store_true')
    q.add_argument('--amount', type=int, help='vault size in sats (default: sized from the deposit that arrives)')
    q.add_argument('--withdrawals', help='optional: withdrawals in sats, comma separated, made automatically by run')
    t = s.add_parser('selftest'); t.add_argument('--level', type=int, default=64, choices=[64, 72, 80, 88])
    r = s.add_parser('run'); r.add_argument('--skip-unpayable', action='store_true',
        help='record a withdrawal the vault cannot pay as skipped and go on')
    w = s.add_parser('withdraw'); w.add_argument('amount', type=int, help='sats, in steps of the vault unit')
    s.add_parser('close'); s.add_parser('status'); s.add_parser('sweep'); s.add_parser('refund')
    a = p.parse_args(); set_dir(a.dir)
    {'plan': cmd_plan, 'run': cmd_run, 'status': cmd_status, 'sweep': cmd_sweep, 'selftest': cmd_selftest, 'withdraw': cmd_withdraw, 'close': cmd_close, 'refund': cmd_refund}[a.cmd](a)


if __name__ == '__main__':
    main()
