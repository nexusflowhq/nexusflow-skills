import { readFileSync } from 'node:fs';

const lines = readFileSync(process.argv[2], 'utf8').replace(/^\uFEFF/, '').replace(/\r?\n$/, '').split(/\r?\n/);
if (lines.shift() !== 'time,kPa' || !lines.length) throw Error('Expected time,kPa and samples');
let previous = '', best;
for (const line of lines) {
  const m = /^((?:[01][0-9]|2[0-3]):[0-5][0-9]),(-?[0-9]+(?:\.[0-9]+)?)$/.exec(line);
  if (!m || m[1] <= previous || !Number.isFinite(Number(m[2]))) throw Error('Invalid sample or out-of-order timestamp');
  previous = m[1];
  if (!best || Number(m[2]) < best.kPa) best = {time: previous, kPa: Number(m[2]), samples: lines.length};
}
console.log(JSON.stringify(best));
