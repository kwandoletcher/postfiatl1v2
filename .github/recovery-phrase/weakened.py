"""Break the code one way at a time and require the phrase tests to fail."""
import os
import re
import subprocess
import sys

R = os.path.abspath(sys.argv[1]) + '/'
P=R+'crates/rpc_sdk/src/root_accounts/phrase.rs'; B=R+'crates/rpc_sdk/src/bin/root_account.rs'
orig={p:open(p).read() for p in (P,B)}
M=[
('control (no change)',P,'',''),
('skip the checksum',P,'Mnemonic::parse_in_normalized(','Mnemonic::parse_in_normalized_without_checksum_check('),
('swap the two roles',P,'Ok((child(ROOT_ROLE), child(EVERYDAY_ROLE)))','Ok((child(EVERYDAY_ROLE), child(ROOT_ROLE)))'),
('ignore the passphrase in derivation',P,'Ok(stretch(&words, &passphrase))','Ok(stretch(&words, ""))'),
('ignore --passphrase-file',B,'passphrase = Zeroizing::new(line.into());','let _ = &mut passphrase;'),
('drop the chain binding',P,'chain_id.as_bytes(),','b"",'),
('allow overwriting',B,'let mut created = Vec::new();','let mut created = Vec::new();\n    for (path, _) in files { let _ = std::fs::remove_file(path); }'),
('ignore the account index',P,'&(account_index | HARDENED).to_be_bytes()','&HARDENED.to_be_bytes()'),
('leave a partial wallet after an error',B,'let _ = std::fs::remove_file(path);','let _ = path;'),
('skip Unicode normalization',P,'out.extend(text.nfkd());','out.push_str(text);'),
('keep capital letters',P,'    words.make_ascii_lowercase();\n',''),
('hash a short phrase as if it were long',P,'if words.len() > key.len() {','if !words.is_empty() {'),
('accept 12 words',P,'words.len() != WORDS','words.len() % 12 != 0'),
('print the path of an unreadable words file',B,'.map_err(|e| format!("cannot read the words or passphrase: {e}"))','.map_err(|e| format!("cannot read the words or passphrase {path}: {e}"))'),
('accept an empty passphrase file',B,'line.is_empty() || line','line'),
('verify-phrase accepts any address',B,'if root.address != expected {\n                return Err("the words','if false {\n                return Err("the words'),
('create-phrase accepts - as a file name',B,'if new && *words == "-"','if false'),
('one PBKDF2 round too few',P,'for _ in 1..2048','for _ in 2..2048'),
('ignore --chain-hash',B,'let mut domain = domain(chain, gen, ver)?;\n            domain.chain_hash = hash;\n            let (passphrase, account_index) = phrase_options(options)?;\n            let new','let domain = domain(chain, gen, ver)?;\n            let (passphrase, account_index) = phrase_options(options)?;\n            let new'),
]
bad=0
try:
    for name,path,a,b in M:
        s=orig[path]
        if a:
            assert s.count(a)==1,(name,s.count(a)); open(path,'w').write(s.replace(a,b))
        r=subprocess.run('cargo +1.95.0 test --release --locked -p postfiat-rpc-sdk --features new-devnet-accounts --test root_accounts recovery_phrase'.split(),cwd=R,capture_output=True,text=True)
        out=r.stdout+r.stderr
        compiled='could not compile' not in out
        failed=re.findall(r'^test recovery_phrase::(\S+) \.\.\. FAILED',out,re.M)
        want = (r.returncode==0) if not a else (compiled and r.returncode!=0 and bool(failed))
        bad+=not want
        print(f"{'OK ' if want else 'BAD'} {name}: exit {r.returncode}, compiled={compiled}, failing tests: {', '.join(failed) or 'none'}",flush=True)
        if not compiled: print(out[-1500:])
        open(path,'w').write(s)
finally:
    for p,s in orig.items(): open(p,'w').write(s)
print('unexpected results:', bad)
sys.exit(bool(bad))
