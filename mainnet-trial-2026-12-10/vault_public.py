"""VaultOp public-network trial: a small profile-sized key-destroyed vault (option C: ladder + feeder + pocket)
on testnet4 or mainnet, through mempool.space. Resumable: run the same command again after any stop.

    python3 vault_public.py plan --network testnet4 --return ADDRESS [--feerate N] [--level 80]
    python3 vault_public.py run                 # waits for the deposit, then does everything
    python3 vault_public.py status              # what has happened, with explorer links
    python3 vault_public.py sweep               # moves any funds still under a live key to the return address

Everything lives in ./trial/ (state.pkl holds live keys until the end: keep it private).
The chain secrets are destroyed after every release is validated and before any is broadcast."""
import socket; _gai = socket.getaddrinfo; socket.getaddrinfo = lambda h, p, f=0, *a, **k: _gai(h, p, socket.AF_INET, *a, **k)
import argparse, hashlib, json, os, pickle, secrets, shutil, struct, sys, time, urllib.request, urllib.error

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
U = 1_000                                   # sats per unit
LADDER = {10: 2, 5: 2}                      # chains: 2 steps of 10 units, 2 steps of 5 units
FEED_UNITS, FEED_STEPS = 10, 2              # feeder: 2 steps of 10 units into pocket locks
REQUESTS = [15, 7, 18, 10]                  # withdrawals, in units: 50 units = the whole vault
DELTA_FEED, DEST_DELTA, DEST_T = 2, 3, 6    # BIP 68 delays in blocks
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
    crash = os.environ.get('VAULT_TEST_CRASH_SAVE')            # test hook 'N:before' or 'N:after'
    if crash and crash == f'{_SAVES}:before': os._exit(9)
    tmp = STATE + '.tmp'
    with open(tmp, 'wb') as f: pickle.dump(st, f); f.flush(); os.fsync(f.fileno())
    os.chmod(tmp, 0o600); os.replace(tmp, STATE)
    if crash and crash == f'{_SAVES}:after': os._exit(9)
    if os.environ.get('VAULT_TEST_SAVECOUNT'):
        with open(os.environ['VAULT_TEST_SAVECOUNT'], 'a') as f: f.write('1\n')

def load():
    with open(STATE, 'rb') as f: return pickle.load(f)

def wsh(script): return b'\x00\x20' + hashlib.sha256(script).digest()

def keypair():
    k = 1 + secrets.randbelow(ecc.N - 1); return k, ecc.compress(ecc.mul(k))

def multisig(m, pubs): return num(m) + b''.join(push(p) for p in pubs) + num(len(pubs)) + b'\xae'

def destination():
    R, O, H = [keypair() for _ in range(3)], [keypair() for _ in range(3)], [keypair() for _ in range(3)]
    script = (b'\x63' + multisig(2, [p for _, p in R]) + b'\x67\x63' + num(DEST_DELTA) + b'\xb2\x75' +
              multisig(2, [p for _, p in O]) + b'\x67' + num(DEST_T) + b'\xb2\x75' + multisig(2, [p for _, p in H]) +
              b'\x68\x68')
    return dict(script=script, spk=wsh(script), R=R, O=O, H=H)

def grind(lock, tx, amount, sequence, out_index):
    sol, tries, secs, steps = search_fixed_sequence(lock, tx, amount, sequence, out_index, tx.outputs[out_index][0],
                                                    log=lambda m: log(m.strip()))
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
    F, Fp, Fd = fr * STEP_VB, fr * POCKET_VB, fr * DEST_VB
    budget = 3 * (Fp + ANCHOR) + 4_000                           # pocket payments one feed may fund, plus nonce room
    level = a.level
    chains = []
    for d, n in sorted(LADDER.items(), reverse=True):
        chains.append(dict(kind='ladder', d=d, n=n, out=d * U + Fd))     # each payout also carries its own spend fee
    chains.append(dict(kind='feeder', d=FEED_UNITS, n=FEED_STEPS, out=FEED_UNITS * U + budget))
    for ch in chains:
        ch['value'] = ch['n'] * (ch['out'] + F + ANCHOR)
        assert ch['n'] * ch['d'] * U <= 50_000_000 or level >= 88, 'above the 0.5 BTC cap for 80.09 bits'
    dep_key, dep_pub = keypair()
    split_fee = fr * SPLIT_VB
    deposit = sum(ch['value'] for ch in chains) + split_fee
    st = dict(network=a.network, ret=a.return_address, ret_key=ret_key, feerate=fr, F=F, Fp=Fp, Fd=Fd, level=level, chains=chains,
              dep_key=dep_key, dep_pub=dep_pub, deposit=deposit, split_fee=split_fee, stage='await_deposit',
              txs={}, events=[], req_i=0, W=0, nxt={i: 0 for i in range(len(chains))}, pocket=[], keys_destroyed=None)
    st['dep_addr'] = segwit_address(net, 0, hash160(dep_pub))
    save(st)
    log(f'planned on {a.network} at {fr} sat/vB, level {level}: send at least {deposit:,} sats '
        f'({deposit / 1e8:.8f} BTC) to {st["dep_addr"]}')
    log(f'vault: ladder {LADDER} x {U} sats, feeder {FEED_STEPS} x {FEED_UNITS} units; withdrawals {REQUESTS} units; '
        f'return address {a.return_address}')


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
            if value < st['Fp'] + ANCHOR + 4_000: bad.append(f'output {k}: pocket lock of {value:,} sats cannot pay its own fee')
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
    if st['stage'] == 'await_deposit':
        if st['network'] == 'regtest':
            parts = int(os.environ.get('SELFTEST_DEPOSITS', 1))         # several small deposits, as from faucets
            for _ in range(parts): be.node.call('sendtoaddress', st['dep_addr'], round(st['deposit'] / parts + 500) / 1e8)
            be.mine(1)
        log(f'waiting for {st["deposit"]:,} sats at {st["dep_addr"]}')
        while True:
            need = 6 if st['network'] == 'mainnet' else 1         # the deposit itself must be buried before the split is signed
            us = [u for u in be.utxos(st['dep_addr']) if u['status'].get('confirmed') and (be.status(u['txid']) or 0) >= need]
            got = sum(u['value'] for u in us)
            if us: log(f'{got:,} of {st["deposit"]:,} sats confirmed so far, in {len(us)} deposit(s)')
            if got >= st['deposit']: break
            be.poll()
        st['funds'] = [(u['txid'], u['vout'], u['value']) for u in us]; st['stage'] = 'split'; save(st)
        log(f'deposits found: {got:,} sats in {len(us)} output(s)')

    if st['stage'] == 'split':
        funds = st.get('funds') or [st['fund']]
        fval = sum(v for _, _, v in funds)
        for ch in st['chains']:
            ch['locks'] = ch.get('locks') or [_p2wsh_lock(st['level']) for _ in range(ch['n'])]
            if ch['kind'] == 'ladder': ch['dests'] = ch.get('dests') or [destination() for _ in range(ch['n'])]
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
        dests = [d['script'] for ch in st['chains'] for d in ch.get('dests', [])]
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
        withdraw(st, be, net)
        st['stage'] = 'destinations'; save(st)

    if st['stage'] == 'destinations':
        spend_destinations(st, be, net)
        st['stage'] = 'done'; save(st)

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
            tx.outputs.append((ANCHOR, P2A))
            seq = NO_REL if (i == 0 or ch['kind'] == 'ladder') else DELTA_FEED
            tries, secs, steps = grind(lock, tx, prev[2], seq, 1 if not last else 0)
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
    ok &= all(sum(1 for v, s in r['tx'].outputs if s == P2A and v == ANCHOR) == 1 for r in rel)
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
        wait_conf(st, be, name, 1)
        st['nxt'][ci] += 1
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
        else:
            avail = [u for u in st['pocket'] if u['status'] == 'Available' and pocket_units(u, st) >= r]
            u = min(avail, key=lambda u: u['value'])
            name = f'pocket-pay-{len([k for k in st["txs"] if k.startswith("pocket-pay")]) + 1}'
            left = u['units'] - r
            new = _p2wsh_lock(st['level']) if left > 0 else None
            u['status'] = 'Reserved'; u['pay'] = name; u['new_lock'] = new; save(st)   # reserve, and keep the change lock, before sign
        tx = Tx(3, 0); tx.inputs.append(Input(u['txid'], u['vout']))
        tx.outputs.append((r * U, script_of_address(st['ret'], net)))
        change = u['value'] - r * U - st['Fp'] - ANCHOR
        if left > 0:                                            # units left: change to a fresh pocket lock
            if change < left * U + st['Fp'] + ANCHOR + 4_000: sys.exit('pocket fee budget too small: planning error')
            tx.outputs.append((change, wsh(new.script)))
        elif change >= 4_000:                                   # only fee budget left: back to the owner
            tx.outputs.append((change, script_of_address(st['ret'], net)))
        else:
            sys.exit('pocket fee budget too small for an exact payment: planning error')
        tx.outputs.append((ANCHOR, P2A))
        grind(u['lock'], tx, u['value'], NO_REL, 1)            # the fee nonce moves the change, never the payment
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

def withdraw(st, be, net):
    feeder = next(i for i, ch in enumerate(st['chains']) if ch['kind'] == 'feeder')
    by_d = {ch['d']: i for i, ch in enumerate(st['chains']) if ch['kind'] == 'ladder'}
    while st['req_i'] < len(REQUESTS):
        a = REQUESTS[st['req_i']]
        if not st.get('actions'):                               # decide once, save, then execute
            log(f'withdrawal {st["req_i"] + 1}: {a} units ({a * U:,} sats)')
            need, acts = a - st['W'], []
            if need <= 0:
                st['W'] -= a; acts = [('note', f'withdrawal {a}: paid from earlier overshoot')]
            else:
                st['W'] = 0; counts = ladder_counts(st); m = sums(counts)
                avail = sorted(pocket_units(u, st) for u in st['pocket'] if u['status'] == 'Available')
                feeds_left = FEED_STEPS - st['nxt'][feeder]
                pk = sum(avail) + FEED_UNITS * feeds_left
                if (m >> need) & 1:
                    acts = [('ladder', by_d[d], k) for d, k in pick(counts, need).items()]
                    acts.append(('note', f'withdrawal {a}: exact from the ladder'))
                else:
                    L = next((L for L in range(need - 1, -1, -1) if (m >> L) & 1 and need - L <= pk), None)
                    if L is None:
                        if not SKIP_UNPAYABLE: sys.exit('this withdrawal cannot be paid: planning error')
                        log(f'withdrawal {st["req_i"] + 1} SKIPPED by the owner (--skip-unpayable): the vault cannot pay it')
                        st['events'].append(f'withdrawal {a}: skipped, not payable from what is left'); st['req_i'] += 1; save(st); continue
                    r = need - L
                    acts = [('ladder', by_d[d], k) for d, k in (pick(counts, L).items() if L else [])]
                    if not any(x >= r for x in avail):
                        if not feeds_left or r > FEED_UNITS: sys.exit('residual needs several pocket payments: not in this trial')
                        acts.append(('feed', feeder, 1))
                    acts += [('pay', r), ('note', f'withdrawal {a}: {L} units from the ladder + {r} exact from the pocket')]
            st['actions'], st['act_i'] = acts, 0; save(st)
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

def spend_dest(st, be, net, d, txid, vout, value, path):
    tx = Tx(2, 0)
    tx.inputs.append(Input(txid, vout, {'recovery': NO_REL, 'owner': DEST_DELTA, 'heirs': DEST_T}[path]))
    tx.outputs.append((value - st['Fd'], script_of_address(st['ret'], net)))
    z = tx.bip143_digest(0, d['script'], value)
    keys = {'recovery': d['R'], 'owner': d['O'], 'heirs': d['H']}[path][:2]
    sel = {'recovery': [b'\x01'], 'owner': [b'\x01', b''], 'heirs': [b'', b'']}[path]
    tx.inputs[0].witness = [b''] + [ecc.der(*ecc.sign(k, z)) for k, _ in keys] + sel + [d['script']]
    assert consensus_ok(tx.serialize().hex(), d['spk'], value)
    return tx

def spend_destinations(st, be, net):
    outs = []
    for ch in st['chains']:
        if ch['kind'] != 'ladder': continue
        for i, r in enumerate(ch['txs']): outs.append((ch['dests'][i], r['tx'].txid(), 0, r['tx'].outputs[0][0]))
    paths = ['recovery', 'owner', 'heirs'] + ['owner'] * (len(outs) - 3)
    for k, ((d, txid, vout, value), path) in enumerate(zip(outs, paths)):
        name = f'destination-{k + 1}-{path}'
        if name in st['txs']: wait_conf(st, be, name, 1); continue
        need = {'recovery': 1, 'owner': DEST_DELTA, 'heirs': DEST_T}[path]
        while (be.status(txid) or 0) < need: be.poll()
        tx = spend_dest(st, be, net, d, txid, vout, value, path)
        publish(st, be, name, tx); wait_conf(st, be, name, 1)
        st['events'].append(f'{name}: {path} path to the return address'); save(st)

def finish(st, be):
    if any((u['status'] in ('Available', 'Reserved') and u.get('lock')) or u['status'] == 'Committed' for u in st['pocket']):
        log('returning what is left in the pocket'); cmd_sweep(None, be); st = load()
    receipt = dict(network=st['network'], keys_destroyed=st['keys_destroyed'], level=st['level'],
                   txs={k: v['txid'] for k, v in st['txs'].items()}, events=st['events'])
    out = os.path.join(DIR, f'{st["network"]}-receipt.json')
    with open(out, 'w') as f: json.dump(receipt, f, indent=1)
    shutil.copy(out, os.path.join(os.path.dirname(DIR), f'{st["network"]}-receipt.json'))
    log(f'DONE: receipt in {out}')
    cmd_status(None)


def cmd_status(_):
    st = load(); link = NETS[st['network']][2]
    print(f'network {st["network"]}, stage {st["stage"]}, level {st["level"]}, deposit {st["deposit"]:,} sats to {st["dep_addr"]}')
    print(f'chain secrets destroyed: {st["keys_destroyed"] or "not yet"}')
    for k, v in st['txs'].items(): print(f'  {k:28s} {link}{v["txid"]}')
    for e in st['events']: print('  -', e)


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
        cmd_plan(a, be); cmd_run(a, be)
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
    t = s.add_parser('selftest'); t.add_argument('--level', type=int, default=64, choices=[64, 72, 80, 88])
    r = s.add_parser('run'); r.add_argument('--skip-unpayable', action='store_true',
        help='record a withdrawal the vault cannot pay as skipped and go on to the destination spends')
    s.add_parser('status'); s.add_parser('sweep')
    a = p.parse_args(); set_dir(a.dir)
    {'plan': cmd_plan, 'run': cmd_run, 'status': cmd_status, 'sweep': cmd_sweep, 'selftest': cmd_selftest}[a.cmd](a)


if __name__ == '__main__':
    main()
