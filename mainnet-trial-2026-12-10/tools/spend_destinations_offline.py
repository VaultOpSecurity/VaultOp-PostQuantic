"""Builds the remaining destination spends of a trial vault offline, exactly as run on mainnet on 10 Dec 2026
(destinations 2 to 4), when the machine could not reach mempool.space from Python. Each spend is checked by the
consensus library inside spend_dest. Broadcast the printed files by hand, e.g. at https://mempool.space/tx/push.
Run from the kit folder: python3 tools/spend_destinations_offline.py trial-mainnet"""
import sys
sys.argv, d = ['x'], sys.argv[1] if len(sys.argv) > 1 else 'trial-mainnet'
sys.path[:0] = ['.', 'PQSB/pqai-btc-everything/implementation-app']
import vault_public as v
v.set_dir(d); st = v.load(); net = v.NETS[st['network']][0]
outs = [(dd, r['tx'].txid(), 0, r['tx'].outputs[0][0]) for ch in st['chains'] if ch['kind'] == 'ladder'
        for dd, r in zip(ch['dests'], ch['txs'])]
paths = ['recovery', 'owner', 'heirs'] + ['owner'] * (len(outs) - 3)
for k, (o, p) in enumerate(zip(outs, paths)):
    if k == 0: continue                      # destination 1 was already broadcast by the kit
    tx = v.spend_dest(st, None, net, *o, p)
    open(f'd{k + 1}.hex', 'w').write(tx.serialize().hex()); print(f'd{k + 1}.hex', p, tx.txid())
