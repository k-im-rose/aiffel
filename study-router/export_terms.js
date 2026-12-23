// 용어 사전(../study-terms-app)의 용어를 data/terms.json으로 내보낸다. 용어가 늘면 다시 실행한다: node export_terms.js
const fs = require('fs'), path = require('path');
const { buildCatalog } = require('../study-terms-app/server/terms.js');
const { terms } = buildCatalog();
const name = Object.fromEntries(terms.map((t) => [t.id, t.term]));
const out = terms.map((t) => ({ id: t.id, term: t.term, ko: t.ko, src: t.src, def: t.def, easy: t.easy, ex: t.ex, related: t.related.map((r) => name[r]).slice(0, 4) }));
fs.writeFileSync(path.join(__dirname, 'data/terms.json'), JSON.stringify(out, null, 0).replace(/\},\{/g, '},\n{') + '\n');
console.log(out.length + '개 저장');
