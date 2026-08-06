const $=s=>document.querySelector(s),picker=$('#picker'),drop=$('#dropzone'),queue=$('#queue'),items=$('#queue-items');
const formatBytes=n=>n<1024?`${n} B`:n<1048576?`${(n/1024).toFixed(1)} KB`:`${(n/1048576).toFixed(1)} MB`;
$('#choose').onclick=()=>picker.click(); drop.onclick=()=>picker.click(); picker.onchange=()=>upload([...picker.files]);
['dragenter','dragover'].forEach(e=>drop.addEventListener(e,x=>{x.preventDefault();drop.classList.add('drag')}));
['dragleave','drop'].forEach(e=>drop.addEventListener(e,x=>{x.preventDefault();drop.classList.remove('drag')}));
drop.addEventListener('drop',e=>upload([...e.dataTransfer.files])); $('#refresh').onclick=loadDocuments;
$('#clear').onclick=()=>items.querySelectorAll('[data-done="true"]').forEach(x=>x.remove());
function upload(files){queue.hidden=false;files.forEach(uploadOne);picker.value=''}
function uploadOne(file){
 const row=$('#upload-template').content.firstElementChild.cloneNode(true),bar=row.querySelector('i'),badge=row.querySelector('.badge');
 row.querySelector('strong').textContent=file.name;row.querySelector('small').textContent=formatBytes(file.size);badge.textContent='Waiting';items.prepend(row);
 const form=new FormData();form.append('file',file);const xhr=new XMLHttpRequest();xhr.open('POST','/documents/upload');
 xhr.upload.onprogress=e=>{if(e.lengthComputable){bar.style.width=`${e.loaded/e.total*100}%`;badge.textContent=`${Math.round(e.loaded/e.total*100)}%`}};
 xhr.onload=()=>{let data={};try{data=JSON.parse(xhr.response)}catch{};row.dataset.done='true';bar.style.width='100%';
  const ok=xhr.status<300&&data.status==='extracted';badge.textContent=ok?'Extracted':'Failed';badge.className=`badge ${ok?'success':'failure'}`;
  if(!ok)row.querySelector('small').textContent=data.error||data.detail||'Upload failed';loadDocuments()};
 xhr.onerror=()=>{row.dataset.done='true';badge.textContent='Network error';badge.className='badge failure'};xhr.send(form);
}
async function loadDocuments(){
 const host=$('#documents');try{const res=await fetch('/documents');if(!res.ok)throw Error();const data=await res.json();$('#count').textContent=`${data.total} document${data.total===1?'':'s'}`;
 host.innerHTML=data.items.length?'':'<div class="empty">No documents yet. Drop files above to begin.</div>';
 data.items.forEach(d=>{const row=document.createElement('article');row.className='document-row';const status=d.status.replace('_',' ');
 row.innerHTML=`<div class="file-icon"></div><div class="document-main"><strong></strong><small>${d.document_type.toUpperCase()} · ${formatBytes(d.size_bytes)} · ${new Date(d.uploaded_at).toLocaleString()}</small></div><span class="badge ${d.status==='extracted'?'success':d.status==='extraction_failed'?'failure':''}">${status}</span><div class="document-actions"><button data-action="retry" title="Reprocess">↻</button><button data-action="delete" title="Delete">Delete</button></div>`;
 row.querySelector('strong').textContent=d.original_filename;row.querySelector('[data-action="retry"]').onclick=()=>act(`/documents/${d.document_id}/reprocess`,'POST');
 row.querySelector('[data-action="delete"]').onclick=()=>{if(confirm(`Delete ${d.original_filename}?`))act(`/documents/${d.document_id}`,'DELETE')};host.append(row)});
 }catch{host.innerHTML='<div class="empty">Could not load the document library.</div>'}}
async function act(url,method){await fetch(url,{method});loadDocuments()} loadDocuments();
