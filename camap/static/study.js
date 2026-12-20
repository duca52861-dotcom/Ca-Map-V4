"use strict";
const el=id=>document.getElementById(id), form=el("vote"), out=document.querySelector("output");
const url=()=>"/study/"+form.dataset.key+"/"+el("pair").value;
function show(){
  for(const side of "AB"){
    el(side).src=url()+"/"+side+"#t=0.1";
    el(side).onplay=()=>el(side==="A"?"B":"A").pause();
  }
  for(const item of form.querySelectorAll("[data-side]"))item.value="";
  for(const option of form.querySelectorAll("[name=choice]"))option.checked=false;
  out.textContent="";
  form.querySelector("button").disabled=false;
}
el("pair").onchange=show;
form.onsubmit=async e=>{
  e.preventDefault();
  const body={judge:el("judge").value,choice:form.elements.choice.value,
    scores:["A","B"].map(s=>Array.from(form.querySelectorAll('[data-side="'+s+'"]'),x=>Number(x.value)))};
  const btn=form.querySelector("button");
  btn.disabled=el("pair").disabled=true;
  try {
    const response=await fetch(url(),{method:"POST",headers:{"Content-Type":"application/json","X-Ca-Map":document.querySelector('meta[name="ca-map"]').content},body:JSON.stringify(body)});
    const result=await response.json();
    if(!response.ok)throw Error(result.error||"Chưa lưu được phiếu");
    out.textContent="Đã ghi phiếu. Có thể chuyển sang cặp tiếp theo.";
  } catch(error) {out.textContent=error.message;btn.disabled=false}
  finally {el("pair").disabled=false}
};
show();
