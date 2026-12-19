// Assemble the static GitHub Pages site in _site/: the front end plus the shared engine modules.
import fs from 'node:fs';

const out = '_site';
fs.rmSync(out, { recursive: true, force: true });
fs.cpSync('public', out, { recursive: true });
fs.mkdirSync(`${out}/src`);
for (const f of ['strategy', 'sim', 'pipeline']) fs.copyFileSync(`src/${f}.js`, `${out}/src/${f}.js`);
fs.writeFileSync(`${out}/.nojekyll`, ''); // serve files as-is, no Jekyll
console.log(`site built in ${out}/`);
