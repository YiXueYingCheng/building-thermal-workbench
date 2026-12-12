function retentionMarks(x){const rows=[];function visit(v){if(!v||typeof v!=='object')return;if(v.mode==='summary_retained'&&v.receipt_sha256){rows.push(v);return;}Object.values(v).forEach(visit);}visit(x);return [...new Map(rows.map(r=>[r.receipt_sha256,r])).values()];}
function retentionBanner(x){const marks=retentionMarks(x);return marks.length?`<p class="warning" role="status"><strong>含 ${marks.length} 项保留汇总结果</strong>：${esc(marks[0].note)}导出包和图表含同一标记。</p>`:'';}
const retentionBatchView=batchResultsView;batchResultsView=function(){return retentionBanner(S.executionResults)+retentionBatchView();};
const retentionComparisonView=comparisonResultsView;comparisonResultsView=function(){return retentionBanner(S.comparisonData)+retentionComparisonView();};
const retentionSetView=rsResultTable;rsResultTable=function(){return retentionBanner(RS.results)+retentionSetView();};
const retentionRaReport=raReport;raReport=function(r){return retentionRaReport(r)+(r.attempt?`<div class="actions"><button data-retention-preview="${esc(r.attempt)}">预览明细清理，保留汇总</button></div><p>先核对允许范围和关联用途。预览不会删除文件。</p>`:'');};
