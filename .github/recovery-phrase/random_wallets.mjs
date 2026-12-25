// 25 fresh wallets: postfiat-root-account creates, the packaged browser module restores, bytes must match.
import { readFileSync, writeFileSync, mkdtempSync, rmSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { randomInt, randomBytes } from 'node:crypto';
import { resolve } from 'node:path';
const BIN = resolve(process.argv[2]), R = resolve('wallet-extension/wasm') + '/';
const w = await import(R+'postfiat_wallet_wasm.js'); w.initSync({module: readFileSync(R+'postfiat_wallet_wasm_bg.wasm')});
let ok=0;
for (let i=0;i<25;i++) {
  const d=mkdtempSync('/tmp/live-'), gen=randomBytes(48).toString('hex'), chain='chain-'+randomBytes(4).toString('hex'), account=randomInt(0,2**31-1), pass=i%2?`p\u00e9 ${randomBytes(6).toString('base64')} \ufb01`:'';
  const opts=['--account-index',String(account)]; if (pass) { writeFileSync(d+'/pass',pass+'\r\n'); opts.push('--passphrase-file','pass'); }
  const c=spawnSync(BIN,['create-phrase',chain,gen,'3','words','root','day',...opts],{cwd:d,encoding:'utf8'});
  const words=readFileSync(d+'/words','utf8');
  const k=w.root_wallet_keygen_from_mnemonic(chain,gen,3,words,pass,account);
  const same=c.status===0 && c.stdout===k.checksummed_address+'\n' && readFileSync(d+'/root','utf8')===k.root_backup_json && readFileSync(d+'/day','utf8')===k.everyday_backup_json;
  // words through a socket on stdin
  const s=spawnSync(BIN,['verify-phrase',chain,gen,'3','-',k.address,...opts],{cwd:d,encoding:'utf8',input:words});
  if (!same || s.status!==0) { console.log('MISMATCH',i,c.stderr,s.stderr); process.exit(1); } ok++;
  rmSync(d,{recursive:true});
}
console.log(`${ok} of 25 wallets byte-identical, all verified over stdin`);
