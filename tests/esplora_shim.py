"""A minimal stand-in for the mempool.space (Esplora) API over a bitcoind regtest node, mining a block every few
seconds. Used only to test vault_public.py's network client without the real site."""
import json, os, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, os.environ['PQSB_HOME'])
from qsb2 import check

node = check.Node(port=int(os.environ.get('SHIM_NODE_PORT', 18950)), extra=('-txindex=1',))
lock = threading.Lock()
def rpc(*a):
    with lock: return node.call(*a)

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, code, body, ctype='text/plain'):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code); self.send_header('Content-Type', ctype); self.send_header('Content-Length', str(len(b)))
        self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        p = self.path.split('/')[1:]
        try:
            if p[:3] == ['blocks', 'tip', 'height']: return self.send(200, str(rpc('getblockcount')))
            if p[:3] == ['v1', 'fees', 'recommended']: return self.send(200, json.dumps(dict(halfHourFee=3)))
            if p[0] == 'tx' and len(p) == 3 and p[2] == 'status':
                try: t = rpc('getrawtransaction', p[1], True)
                except RuntimeError: return self.send(200, json.dumps(dict(confirmed=False)))   # as mempool.space does
                if t.get('confirmations'):
                    h = rpc('getblockheader', t['blockhash'])['height']
                    return self.send(200, json.dumps(dict(confirmed=True, block_height=h)))
                return self.send(200, json.dumps(dict(confirmed=False)))
            if p[0] == 'tx' and len(p) == 3 and p[2] == 'hex':
                try: return self.send(200, rpc('getrawtransaction', p[1]))
                except RuntimeError: return self.send(404, 'Transaction not found')
            if p[0] == 'tx' and len(p) == 4 and p[2] == 'outspend':
                return self.send(200, json.dumps(dict(spent=rpc('gettxout', p[1], int(p[3])) is None)))
            if p[0] == 'address' and p[2] == 'utxo':
                s = rpc('scantxoutset', 'start', [f'addr({p[1]})'])
                return self.send(200, json.dumps([dict(txid=u['txid'], vout=u['vout'], value=round(u['amount'] * 1e8),
                                                       status=dict(confirmed=True)) for u in s['unspents']]))
        except Exception as e:
            return self.send(500, str(e))
        self.send(404, 'not found')
    def do_POST(self):
        raw = self.rfile.read(int(self.headers['Content-Length'])).decode()
        try: self.send(200, rpc('sendrawtransaction', raw))
        except RuntimeError as e: self.send(400, f'sendrawtransaction RPC error: {e}')

def miner():
    while True:
        time.sleep(2); rpc('generatetoaddress', 1, node.addr)

def funder(statedir, ):
    import pickle
    while True:
        time.sleep(1)
        f = os.path.join(statedir, 'state.pkl')
        if os.path.exists(f):
            st = pickle.load(open(f, 'rb'))
            if st['stage'] == 'await_deposit':
                rpc('sendtoaddress', st['dep_addr'], (st['deposit'] or int(os.environ.get('SHIM_DEPOSIT', 123_457))) / 1e8); print('shim: deposit sent', flush=True); return

if __name__ == '__main__':
    port = int(sys.argv[1]); statedir = sys.argv[2]
    print('RETURN', rpc('getnewaddress'), flush=True)
    threading.Thread(target=miner, daemon=True).start()
    threading.Thread(target=funder, args=(statedir,), daemon=True).start()
    try: ThreadingHTTPServer(('127.0.0.1', port), H).serve_forever()
    finally: node.stop()
