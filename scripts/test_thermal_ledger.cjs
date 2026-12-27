'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const script = fs.readFileSync(path.join(__dirname, '../building-workbench-next/static/thermal-library.js'),'utf8');
const {percent,grid} = vm.runInNewContext(script.replace('return {result,pair};','return {result,pair,grid,percent};') + '\nThermalLibrary;', {
  esc: s=>String(s),document: {addEventListener(){}}
});
const tol = 1e-7/3.6e6;
for (const x of [null,NaN,0,-2,tol,2.65e-16]) assert.equal(percent(x,3.47e-16,tol),'');
assert.equal(percent(20,18,tol),'-10.00%');
assert.equal(percent(20,21,tol),'+5.00%');
assert.equal(percent(2,null,tol),'');
assert.equal(percent(2,1,null),'');
const table=grid({hl:2.65e-16,zt:20,st:40},{hl:3.47e-16,zt:18,st:42},['一','二'],tol);
assert.match(table,/排序反转/);
assert.match(table,/近零/);
assert.match(table,/\+5.00%/);
assert.doesNotMatch(table.split('送风加湿潜热')[1].split('</tr>')[0],/%/);
console.log('Thermal ledger percentages verified');
