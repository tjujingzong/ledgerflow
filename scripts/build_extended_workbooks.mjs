// Optional visual fixture authoring. Application ingestion remains Python-only.
import fs from 'node:fs/promises';
import path from 'node:path';
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';
const [planPath, modules] = process.argv.slice(2);
const require = createRequire(path.join(modules, '__fixture_loader__.js'));
const {Workbook, SpreadsheetFile} = await import(pathToFileURL(require.resolve('@oai/artifact-tool')).href);
const plans = JSON.parse(await fs.readFile(planPath, 'utf8'));
const previews = process.env.LEDGERFLOW_FIXTURE_PREVIEWS;
if (previews) await fs.mkdir(previews, {recursive:true});
for (const plan of plans) {
  const book = Workbook.create();
  for (const [name, title, headers, rows] of plan.sheets) {
    const sheet = book.worksheets.add(name);
    const n = headers.length;
    const matrix = [Array.from({length:n}, (_, i)=>i===0?title:null), headers, ...rows];
    sheet.getRangeByIndexes(0, 0, matrix.length, n).values = matrix;
    const all = sheet.getRangeByIndexes(0, 0, matrix.length, n);
    all.format.font = {name:'Microsoft YaHei', size:11, color:'#202C37'};
    all.format.rowHeight = 29;
    all.format.columnWidth = 17;
    all.format.borders = {preset:'all', style:'thin', color:'#D9D9D9'};
    sheet.getRangeByIndexes(0, 0, 1, n).merge();
    sheet.getRangeByIndexes(0, 0, 1, n).format.font = {size:14, bold:true};
    sheet.getRangeByIndexes(0, 0, 1, n).format.rowHeight = 40;
    sheet.getRangeByIndexes(1, 0, 1, n).format.fill = '#E5EDF3';
    sheet.getRangeByIndexes(1, 0, 1, n).format.font = {bold:true};
    sheet.getRangeByIndexes(matrix.length-1, 0, 1, n).format.fill = '#F0F3F5';
    for (let col=0; col<n; col++) {
      if (rows.some(r=>typeof r[col]==='number')) sheet.getRangeByIndexes(2,col,rows.length,1).setNumberFormat('#,##0.00;[Red](#,##0.00);0.00');
    }
    sheet.freezePanes.freezeRows(2);
    sheet.showGridLines = false;
  }
  await book.recalculate();
  const scan = await book.inspect({kind:'match',searchTerm:'#REF!|#DIV/0!|#VALUE!|#NAME\\?|#NUM!|#NULL!|#SPILL!',options:{useRegex:true,maxResults:10},maxChars:1000});
  console.log(scan.ndjson);
  await (await SpreadsheetFile.exportXlsx(book)).save(plan.path);
  // Export may emit a diagnostic sibling; keep it out of the fixture dataset.
  await fs.rm(`${plan.path}.inspect.ndjson`, {force:true});
  if (previews) for (const [name] of plan.sheets) {
    const blob=await book.render({sheetName:name, autoCrop:'all', scale:1, format:'png'});
    await fs.writeFile(path.join(previews,`${path.basename(plan.path,'.xlsx')}-${name}.png`),new Uint8Array(await blob.arrayBuffer()));
  }
  console.log(`Exported ${path.basename(plan.path)}`);
}
