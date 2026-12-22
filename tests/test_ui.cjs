const fs = require('fs');
const vm = require('vm');
const html = fs.readFileSync(require('path').join(__dirname, '..', 'static', 'index.html'), 'utf8');
const ids = [...html.matchAll(/\bid="([^"]+)"/g)].map(x => x[1]);
const duplicates = ids.filter((x,i) => ids.indexOf(x)!==i);
if (duplicates.length) throw new Error('Duplicate IDs: '+duplicates.join(', '));
for (const id of ['source','analyze','findingsPanel','vaguePanel','briefPanel','checklistPanel','questionsPanel','exportPanel']) {
  if (!ids.includes(id)) throw new Error('Missing required UI element: '+id);
}
if (!html.includes('--cream:#f4eedf') || !html.includes('--yellow:#ffc72c') || !html.includes('--blue:#303bd5') || !html.includes('PROMPT') || !html.includes('BRIDGE')) throw new Error('PDF-inspired PromptBridge visual identity is incomplete.');
for (const id of ['topic','request','outputTypes','tone','audience','language','length','promptPreview','refinePrompt','generate','provider','apiKey','model']) if (!ids.includes(id)) throw new Error('Missing PromptBridge MVP control: '+id);
const appJs = fs.readFileSync(require('path').join(__dirname, '..', 'static', 'app.js'), 'utf8');
new vm.Script(appJs);
console.log('UI checks passed: unique IDs, required workflow panels, preserved theme, valid JavaScript.');
