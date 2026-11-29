// Local-source, transportless PX-35 consumer. Never a protected sender.
import { createHash } from 'node:crypto';
import { lstatSync, readdirSync, readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const commit = 'b0f9dea8aa78bf0548f239af7f178f383748d722';
const digest = 'f8d034c127fe615659550e96c4d19345a5bbfa5bdcbec4e7bef1a838410260b2';
const sha = (bytes) => createHash('sha256').update(bytes).digest('hex');
const input = JSON.parse(readFileSync(0, 'utf8'));
const root = resolve(input.source);
function regular(path, directory = false) {
  const info = lstatSync(path);
  if (info.isSymbolicLink() || (directory ? !info.isDirectory() : !info.isFile() || info.nlink !== 1)) {
    throw new Error('Pilot source must be a regular, non-aliased export');
  }
}
// No config discovery, executable override, Git invocation or credentials.
for (let path = root; ; path = resolve(path, '..')) {
  regular(path, true);
  if (resolve(path, '..') === path) break;
}
const files = ['package.json'];
function walk(rel) {
  regular(join(root, rel), true);
  for (const name of readdirSync(join(root, rel)).sort()) {
    const child = join(rel, name);
    if (lstatSync(join(root, child)).isDirectory()) walk(child);
    else { regular(join(root, child)); files.push(child); }
  }
}
walk('src'); walk('schemas');
const actual = sha(files.sort().map((p) => {
  regular(join(root, p));
  return `${p}\0${sha(readFileSync(join(root, p)))}\n`;
}).join(''));
if (actual !== digest) throw new Error('Pilot source identity mismatch; no import');
const { openBoard } = await import(pathToFileURL(join(root, 'src/providers/index.js')));
if (input.cfg?.provider !== 'plane') throw new Error('Only explicit Plane proposal binding is integrated');
class NoTransport {
  constructor() {
    return new Proxy({}, { get() { throw new Error('ordinary Pilot transport forbidden'); } });
  }
}
const board = openBoard(input.cfg, NoTransport);
const capabilities = board.protectedPM.capabilities();
// A request is explicit proposal data only. Null means observation was incomplete;
// never manufacture native identities, revisions or a resume readback to fill it.
const receipt = input.proposal === null ? null : await board.protectedPM.mutate(input.proposal);
console.log(JSON.stringify({ source: { commit, sha256: actual }, capabilities, receipt }));
