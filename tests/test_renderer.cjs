// Wiring regression checks using the shipped renderer, with a minimal DOM test harness.
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const path = require('path');
const filename = path.join(__dirname, '../src/unmochon_live/ui/static/app.js');
let source = fs.readFileSync(filename, 'utf8');
source = source.replace(/\}\(\)\);\s*$/, 'globalThis.testRenderer = {renderCard, renderResults, viewerURL}; }());');
const output = {innerHTML: ''};
const context = {URL, URLSearchParams, location: {origin: 'http://localhost:8000', search: ''},
  document: {addEventListener() {}, getElementById() {return output;}, querySelector() {return null;}, querySelectorAll() {return [];}}};
vm.createContext(context); vm.runInContext(source, context);
const renderer = context.testRenderer;
const result = {question: 'query', route: 'RAG', status: 'EVIDENCE_FOUND', backend: 'original_hybrid_two_stage',
  elapsed_ms: 1, evidence: [{id: 'c', text: '<script>bad()</script> exact clause', page: 7,
  title: '<img src=x onerror=bad()>', source_kind: 'corpus_clause', confidence_tier: 'high',
  extracted: [{label: 'বয়স', value: '৬৫'}], explanation: 'Original explanation <b>escaped</b>',
  source_url: 'https://example.gov.bd/source', viewer_url: '/pdfjs/web/viewer.html?file=/pdf/policy.pdf#page=7&search=exact&highlight=true'}]};
renderer.renderResults(result);
// Compact rows: explanations and extracted-value boxes live in the PDF viewer panel, not here.
assert(!output.innerHTML.includes('class="extracted-values"'));
assert(!output.innerHTML.includes('class="explanation-box"'));
assert(output.innerHTML.includes('class="res-row"'));
assert(output.innerHTML.includes('/pdfjs/web/viewer.html'));
assert(output.innerHTML.includes('&amp;clause=c'), 'viewer link carries the clause id for the tooltip');
assert(output.innerHTML.includes('পৃষ্ঠা ৭'));
assert(!output.innerHTML.includes('class="diagnostics"'), 'diagnostics only with ?debug=1');
assert(output.innerHTML.includes('https://example.gov.bd/source'));
assert(output.innerHTML.includes('&lt;script&gt;bad()&lt;/script&gt;'));
assert(!output.innerHTML.includes('<script>'));
assert(!output.innerHTML.includes('<img src=x'));
result.evidence[0].source_url = 'javascript:alert(1)';
result.evidence[0].viewer_url = 'https://evil.example/pdfjs/web/viewer.html';
renderer.renderResults(result);
assert(!output.innerHTML.includes('javascript:'));
assert(!output.innerHTML.includes('evil.example'));
// Web result: title links to the page with a text fragment that highlights the quoted sentence.
renderer.renderResults({question: 'ভোটার নিবন্ধন', status: 'EVIDENCE_FOUND', route: 'LIVE', evidence: [{id: 'w', source_kind: 'official_web',
  title: 'NID', source_url: 'https://ec.gov.bd/page', text: 'কনটেন্টটি শেষ হাল-নাগাদ করা হয়েছে: ২ মার্চ ২০২৬\nনতুন ভোটার নিবন্ধন এর জন্য ফরম ০২ নির্ভুলভাবে পূরণ করতে হবে।'}]});
assert(output.innerHTML.includes('https://ec.gov.bd/page#:~:text='));
assert(output.innerHTML.includes('শেষ হালনাগাদ'), 'last-updated moved into source details');
assert(!/res-snippet">[^<]*হাল-নাগাদ/.test(output.innerHTML), 'boilerplate kept out of the snippet');
result.conflicts = [{label:'বয়স', values:[{value:'৬৫', date_display:'2025', display_name:'New',is_current:true},{value:'৬০',date_display:'2013',display_name:'Old',is_current:false}]}];
renderer.renderResults(result);
assert(output.innerHTML.includes('class="conflict-card"'));
assert(output.innerHTML.includes('is-current'));
assert(output.innerHTML.includes('is-superseded'));
console.log('Renderer checks passed: compact rows, PDF links with clause id, web text-fragment links, conflicts, escaping, unsafe URL rejection.');
