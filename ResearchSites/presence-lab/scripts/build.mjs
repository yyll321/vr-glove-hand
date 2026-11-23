import {readFileSync,writeFileSync,mkdirSync,copyFileSync,existsSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
process.chdir(fileURLToPath(new URL('..',import.meta.url)));
const html=readFileSync('src/index.html','utf8').replace('/* APP_SCRIPT */',()=>readFileSync('src/app.js','utf8')).replace('/* APP_STYLE */',()=>readFileSync('src/style.css','utf8'));
const seed=JSON.parse(readFileSync('src/seed.json','utf8'));
const worker=readFileSync('worker/index.js','utf8').replace('__PAGE__',()=>JSON.stringify(html)).replace('__SEED__',()=>JSON.stringify(seed));
mkdirSync('dist/server',{recursive:true});
writeFileSync('dist/server/index.js',worker);
if (existsSync('.openai/hosting.json')) {
  mkdirSync('dist/.openai',{recursive:true});
  copyFileSync('.openai/hosting.json','dist/.openai/hosting.json');
}
console.log('Built embedded Worker, '+seed.papers.length+' source-linked papers, D1 persistence.');
