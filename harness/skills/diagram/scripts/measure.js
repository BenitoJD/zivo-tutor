(function(){
  var pre = document.getElementById('diagram-check');
  function out(o){ pre.textContent = JSON.stringify(o); }
  try {
    var svg = document.querySelector('svg');
    if (!svg) { out({ok:false, issues:['no svg found']}); return; }
    var vb = svg.viewBox && svg.viewBox.baseVal;
    var vbW = vb && vb.width > 0 ? vb.width : svg.clientWidth;
    var vbH = vb && vb.height > 0 ? vb.height : svg.clientHeight;
    var root = svg.getBoundingClientRect();
    var sx = vbW / (root.width || vbW), sy = vbH / (root.height || vbH);
    function rnd(n){ return Math.round(n*100)/100; }
    function box(el){ var r=el.getBoundingClientRect(); return {x:(r.left-root.left)*sx, y:(r.top-root.top)*sy, w:r.width*sx, h:r.height*sy}; }
    function clean(s){ return (s||'').replace(/\s+/g,' ').trim().slice(0,70); }
    var texts = [];
    Array.prototype.slice.call(svg.querySelectorAll('text')).forEach(function(el){
      var b=box(el); var label=clean(el.textContent);
      if(!label || b.w<=0 || b.h<=0) return;
      var fs=parseFloat(getComputedStyle(el).fontSize)||16;
      texts.push({label:label,x:b.x,y:b.y,w:b.w,h:b.h,fs:fs});
    });
    var shapes = [];
    Array.prototype.slice.call(svg.querySelectorAll('rect,circle,ellipse,line,polyline,polygon,path')).forEach(function(el){
      var b=box(el); if(b.w<=0 || b.h<=0) return;
      shapes.push({tag:el.tagName.toLowerCase(),x:b.x,y:b.y,w:b.w,h:b.h});
    });
    function inter(a,b){
      var x=Math.max(0,Math.min(a.x+a.w,b.x+b.w)-Math.max(a.x,b.x));
      var y=Math.max(0,Math.min(a.y+a.h,b.y+b.h)-Math.max(a.y,b.y));
      return x*y;
    }
    function inside(a,b,eps){ return a.x>=b.x-eps && a.y>=b.y-eps && a.x+a.w<=b.x+b.w+eps && a.y+a.h<=b.y+b.h+eps; }
    var issues=[];
    texts.forEach(function(t){
      if(t.x<3 || t.y<3 || t.x+t.w>vbW-3 || t.y+t.h>vbH-3) issues.push('TEXT_OUTSIDE ' + t.label + ' bbox(' + [t.x,t.y,t.w,t.h].map(rnd).join(',') + ') viewBox=' + rnd(vbW) + 'x' + rnd(vbH));
      if(t.fs<13.5) issues.push('TEXT_TOO_SMALL ' + t.label + ' ' + rnd(t.fs) + ' units');
    });
    for(var i=0;i<texts.length;i++) for(var j=i+1;j<texts.length;j++){
      var a=texts[i], b=texts[j]; var ar=inter(a,b);
      if(ar>2.0) issues.push('TEXT_OVERLAP ' + a.label + ' + ' + b.label + ' area=' + rnd(ar));
    }
    var rects=shapes.filter(function(s){return s.tag==='rect';});
    texts.forEach(function(t){
      rects.forEach(function(r){
        var ov=inter(t,r);
        if(ov>2.0 && !inside(t,r,1.2)) issues.push('TEXT_CROSSES_BOX ' + t.label + ' vs rect(' + [r.x,r.y,r.w,r.h].map(rnd).join(',') + ') overlap=' + rnd(ov));
      });
    });
    shapes.forEach(function(s){
      if(s.x<-1.5 || s.y<-1.5 || s.x+s.w>vbW+1.5 || s.y+s.h>vbH+1.5) issues.push('SHAPE_OUTSIDE ' + s.tag + ' bbox(' + [s.x,s.y,s.w,s.h].map(rnd).join(',') + ')');
    });
    var seen={}, uniq=[];
    issues.forEach(function(x){ if(!seen[x]){ seen[x]=1; uniq.push(x); }});
    out({ok:uniq.length===0, viewBox:[rnd(vbW),rnd(vbH)], textCount:texts.length, shapeCount:shapes.length, issues:uniq, texts:texts.map(function(t){return {label:t.label,x:rnd(t.x),y:rnd(t.y),w:rnd(t.w),h:rnd(t.h),fontUnits:rnd(t.fs)};})});
  } catch(e) { out({ok:false, issues:['measure error: ' + String(e).slice(0,200)]}); }
})();