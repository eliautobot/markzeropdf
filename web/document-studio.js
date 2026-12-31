import {deliveryPanel} from './delivery.js';
import {comparison} from './compare.js';
import {pdfActions} from './pdf-actions.js';
import {redactionTool} from './redact.js';
// Both Quick Find and the tool panel use the same ordered command groups.
export const toolGroups=[
  ['Organize',[['pages','Pages & split PDF','pages'],['merge','Merge PDFs','plus'],['rotate','Rotate pages','rotate'],['outline','Bookmarks','outline']]],
  ['Edit & protect',[['forms','Fill a form','forms'],['signature','Sign by hand','sign'],['ocr','Recognize text','scan'],['redact','Redact a copy','redact'],['compress','Compress PDF','layers']]],
  ['Review',[['compare','Compare revisions','compare'],['measure','Measure','measure'],['takeoff','Quantity takeoff','layers'],['register','All review items','review'],['styles','Tool sets','layers'],['signoff','Sign-off','shield']]],
  ['Output',[['output','Preview & deliver','send'],['save-as','Save as…','save'],['print','Print…','print']]]
];
export function documentTools(host){
  const {selected,current,esc,icon,api,flash,button,running}=host;
  const kit={render({root}){
    const group=(name,rows)=>'<h3 class="tools-heading">'+name+'</h3><div class="tool-list">'+rows.map(r=>button(...r)).join('')+'</div>';
    root.innerHTML=toolGroups.map(([name,items])=>group(name,items)).join('');
  }};
  const output=deliveryPanel(host);
  return {panels:{kit,output,...pdfActions(host),redact:redactionTool(host),compare:comparison(host)}};
}
