"use strict";
const el=id=>document.getElementById(id),form=el("vote");
if(form){
  const out=document.querySelector("output"),btn=form.querySelector("button");
  const url=()=>"/evaluate/"+el("film").value;
  const show=()=>{
    el("movie").src=url()+"#t=0.1";
    for(const item of form.querySelectorAll("[data-score]"))item.value="";
    for(const option of form.querySelectorAll("[name=error]"))option.checked=false;
    out.textContent="";btn.disabled=false;
  };
  el("film").onchange=show;
  form.onsubmit=async e=>{
    e.preventDefault();
    const body={judge:el("judge").value,violation:form.elements.error.value==="yes",
      scores:Array.from(form.querySelectorAll("[data-score]"),s=>Number(s.value))};
    btn.disabled=el("film").disabled=true;
    try{
      const r=await fetch(url(),{method:"POST",body:JSON.stringify(body),
        headers:{"Content-Type":"application/json","X-Ca-Map":document.querySelector('meta[name="ca-map"]').content}});
      const d=await r.json();
      if(!r.ok)throw Error(d.error||"Chưa ghi được phiếu");
      out.textContent="Đã ghi nhận điểm cho video này.";
    }catch(e){out.textContent=e.message;btn.disabled=false}
    finally{el("film").disabled=false}
  };
  show();
}
