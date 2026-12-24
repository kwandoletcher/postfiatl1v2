"""Remove or loosen one rule of the fix at a time and run that reader's own tests. Every copy must fail."""
import os
import subprocess
import sys
os.chdir(sys.argv[1])
PY,JS='python/postfiat_rpc/message_protocol.py','wallet-proxy/message-protocol.js'
C=[(PY,'visibility check removed','if header.visibility not in (Visibility.PUBLIC, Visibility.PRIVATE, Visibility.SEALED):\n        raise MessageProtocolError(f"unsupported M','if False:\n        raise MessageProtocolError(f"unsupported M'),
(PY,'header suite check removed','if header.cipher_suite != required_suite:','if False:'),
(PY,'header suite check on PUBLIC only','if header.cipher_suite != required_suite:','if header.visibility == Visibility.PUBLIC and header.cipher_suite != required_suite:'),
(PY,'header suite check on encrypted only','if header.cipher_suite != required_suite:','if header.visibility != Visibility.PUBLIC and header.cipher_suite != required_suite:'),
(PY,'suite 3 allowed in header','if header.cipher_suite != required_suite:','if header.cipher_suite not in (required_suite, 3):'),
(PY,'wrap suite check removed','if enc_header.cipher_suite != required_suite:','if False:'),
(PY,'suite 3 allowed in wrap','if enc_header.cipher_suite != required_suite:','if enc_header.cipher_suite not in (required_suite, 3):'),
(PY,'!= weakened to <','if enc_header.cipher_suite != required_suite:','if enc_header.cipher_suite < required_suite:'),
(PY,'header != weakened to >','if header.cipher_suite != required_suite:','if header.cipher_suite > required_suite:'),
(JS,'header suite check removed','if (header.cipher_suite !== requiredSuite) {','if (false) {'),
(JS,'header suite check on PUBLIC only','if (header.cipher_suite !== requiredSuite) {','if (header.visibility === Visibility.PUBLIC && header.cipher_suite !== requiredSuite) {'),
(JS,'header suite check on encrypted only','if (header.cipher_suite !== requiredSuite) {','if (header.visibility !== Visibility.PUBLIC && header.cipher_suite !== requiredSuite) {'),
(JS,'suite 3 allowed in header','if (header.cipher_suite !== requiredSuite) {','if (header.cipher_suite !== requiredSuite && header.cipher_suite !== 3) {'),
(JS,'wrap suite check removed','if (encryptionHeader.cipher_suite !== requiredSuite) {','if (false) {'),
(JS,'suite 3 allowed in wrap','if (encryptionHeader.cipher_suite !== requiredSuite) {','if (encryptionHeader.cipher_suite !== requiredSuite && encryptionHeader.cipher_suite !== 3) {'),
(JS,'unknown suites allowed','if (encryptionHeader.cipher_suite !== requiredSuite) {','if (encryptionHeader.cipher_suite !== requiredSuite && encryptionHeader.cipher_suite < 4) {')]
def run(p):
    if p==PY: return subprocess.run([sys.executable,'-m','pytest','-q','-x','python/tests/test_message_protocol.py'],env={**os.environ,'PYTHONPATH':'python'},capture_output=True).returncode
    return subprocess.run(['node','test_message_protocol.js'],cwd='wallet-proxy',capture_output=True).returncode
print('unedited',run(PY),run(JS)); bad=0
for p,n,a,b in C:
    s=open(p,newline='').read(); assert s.count(a)==1,(n,s.count(a))
    try: open(p,'w',newline='').write(s.replace(a,b)); r=run(p)
    finally: open(p,'w',newline='').write(s)
    bad+=r==0; print('caught' if r else 'MISSED',p.split('/')[-1],n)
print(len(C),'copies, missed',bad)
