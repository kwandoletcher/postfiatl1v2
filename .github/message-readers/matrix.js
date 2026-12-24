'use strict';
// Build signed envelopes with every visibility and suite label, using real ML-DSA-65, X-Wing and
// XChaCha20-Poly1305, then read them with the JavaScript opener. Usage: node matrix.js build|read SDK_DIR FILE
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const [mode, sdk, file] = process.argv.slice(2);
const mp = require(path.resolve(sdk, 'message-protocol.js'));
const hex = (b) => Buffer.from(b).toString('hex');
const V2 = 'postfiat-l1-v2/xwing-wrap/private/v2';

async function build() {
  const { mlDsa65, xwing } = await mp.loadPqModules();
  const sender = mlDsa65.keygen(crypto.randomBytes(32));
  const bob = await mp.generateRotatableXWingKeypair();
  const cases = [];
  async function add(visibility, headerSuite, wrapSuite, label) {
    const header = mp.encodeMessageHeader({
      protocol_version: 1, chain_id: 'test', sender_account: mp.deriveAccountAddress(sender.publicKey),
      kind: mp.ContentKind.CHAT, visibility, cipher_suite: headerSuite, schema_id: mp.SCHEMA_ID.TEXT_V1,
    });
    let enc = Buffer.alloc(0), body = Buffer.from('hello'), secret = '';
    if (visibility !== 1) {
      label ||= visibility === 2 ? V2 : mp.DOMAIN_XWING_WRAP_INFO;
      const aad = mp.computeAadContext('test', header, 0);
      const cek = crypto.randomBytes(32), n1 = crypto.randomBytes(24), n2 = crypto.randomBytes(24);
      const { cipherText, sharedSecret } = xwing.encapsulate(bob.publicKey);
      const info = label === V2 ? `${label}/${crypto.createHash('sha256').digest('hex')}` : label;
      const kek = mp.deriveXWingWrapKek(Buffer.from(sharedSecret), aad, bob.keyId, info);
      secret = hex(sharedSecret);
      enc = mp.encodeXWingEncryptionHeader({
        cipher_suite: wrapSuite, aead_nonce: n1, aad_context: aad, chunk_index: 0, kdf_info: label,
        recipients: [{ recipient_key_id: bob.keyId, xwing_ciphertext: Buffer.from(cipherText), wrap_nonce: n2,
          wrapped_cek: await mp.xchacha20Poly1305Encrypt(kek, n2, cek, aad) }],
        cek_commitment: mp.computeCekCommitment(cek, aad),
      });
      body = await mp.xchacha20Poly1305Encrypt(cek, n1, body, aad);
    }
    const preimage = mp.envelopeSigningPreimage(1, header, enc, body);
    cases.push({ visibility, headerSuite, wrapSuite, unbound: visibility !== 1 && visibility !== 3 && label !== V2, secret,
      envelope: hex(mp.encodeEnvelope({ version: 1, header_bytes: header, encryption_header_bytes: enc, body_bytes: body,
        signature_algorithm: 1, sender_pubkey: Buffer.from(sender.publicKey),
        signature: Buffer.from(mlDsa65.sign(preimage, sender.secretKey)) })) });
  }
  for (const h of [0, 1, 2, 3]) await add(1, h, null);
  for (const v of [0, 2, 3]) for (const h of [0, 1, 2, 3]) for (const w of [0, 1, 2, 3]) await add(v, h, w, v === 0 ? V2 : undefined);
  await add(2, 2, 2, mp.DOMAIN_XWING_WRAP_INFO);
  await add(0, 2, 2, mp.DOMAIN_XWING_WRAP_INFO);
  fs.writeFileSync(file, JSON.stringify({ keyId: hex(bob.keyId), secretKey: hex(bob.secretKey), cases }));
}

async function read() {
  const doc = JSON.parse(fs.readFileSync(file));
  for (const c of doc.cases) {
    let out;
    try {
      const r = await mp.openEnvelope(Buffer.from(c.envelope, 'hex'), {
        recipientKeyId: Buffer.from(doc.keyId, 'hex'), recipientXWingSecretKey: Buffer.from(doc.secretKey, 'hex') });
      out = r.plaintextBody.toString() === 'hello' ? 'opened' : 'garbled';
    } catch (e) { out = e.name === 'MessageProtocolError' ? 'refused' : `crashed ${e.name}`; }
    console.log(`${c.visibility} ${c.headerSuite} ${c.wrapSuite ?? '-'} ${c.unbound ? 'unbound' : 'normal'} ${out}`);
  }
}
({ build, read })[mode]().catch((e) => { console.error(e); process.exit(1); });
