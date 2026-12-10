(function(){
  var CB=window.CB,MT=window.MinecraftTextures;if(!CB||!MT)return;
  var $=function(s,r){return (r||document).querySelector(s)},$$=function(s,r){return [].slice.call((r||document).querySelectorAll(s))};
  var D=CB.D,ic=CB.ic,esc=CB.esc,ed=$('#ed'),codec=window.TextureCodec,TA=window.TextureAnimation;
  var SKIN=[Object.assign({},MT.resolve('entity/player/wide/steve'),{id:'skin',n:'Skin',cat:'Skin'})];

  /* ---------- state ---------- */
  var E={p:null,catalog:MT,loading:false,docs:{},pending:{},open:[],cur:null,last:null,doc:null,faceModel:null,tool:'pencil',color:'#7AC24A',alpha:100,size:1,mx:false,my:false,zoom:16,grid:true,uv:true,cat:'',q:'',page:0,res:[],ri:0,lb:0};
  var BC={},hover=null,drag=null,activeToken=0,clipboard=null;
  var thumbnailStates=new WeakMap(), TEXTURES_PER_PAGE=24;
  var panning=null,lastTool=null,PALETTE_PAGE=16,frameClipboard=null,spaceHand=null;
  var TOOL_HELP={
    pencil:['Draw','Drag on the canvas to draw.','B'],
    eraser:['Erase','Drag to erase pixels.','E'],
    fill:['Fill','Click to fill connected pixels of the same color.','G'],
    pick:['Pick','Click a pixel to reuse its color.','I'],
    line:['Line','Drag to draw a line.','L'],
    rect:['Rectangle','Drag an outline. Hold Shift to fill it.','R'],
    ellipse:['Ellipse','Drag an oval. Hold Shift to fill it.','O'],
    select:['Select','Drag to select pixels, then copy or clear.','M'],
    light:['Lighten','Drag to make pixels lighter.','U'],
    dark:['Darken','Drag to make pixels darker.','D'],
    glow:['Glow','Drag to add a bright center and a soft halo in the selected color.','J']
  };
  var toolKeys=new Map(),toolButtons=$$('#edTools button[data-t]');
  Object.keys(TOOL_HELP).forEach(function(tool){toolKeys.set(TOOL_HELP[tool][2].toLowerCase(),tool);});
  var toolShortcuts=toolButtons.slice(0,8).map(function(button,index){
    var tool=button.dataset.t,help=TOOL_HELP[tool],number=String(index+1),keys=number+' / '+help[2];
    toolKeys.set(number,tool);
    button.setAttribute('aria-keyshortcuts',number+' '+help[2]);
    button.title=help[1]+' · '+keys;
    return [tool==='pick'?'Pick color':help[0],keys];
  });
  var ec=$('#ec'),eo=$('#eo'),ectx=ec.getContext('2d'),octx=eo.getContext('2d'),wrap=$('#edWrap'),tintCanvas=document.createElement('canvas');
  tintCanvas.id='et';tintCanvas.setAttribute('aria-hidden','true');wrap.insertBefore(tintCanvas,eo);
  var preview=new window.MinecraftPreview(function(id){return getDoc(id)},function(id){if(entry(id))pickRes(id,true)});
  var packSession=null;
  var picker=new window.ColorChooser({button:$('#edCol'),read:function(){return {hex:E.color,alpha:E.alpha}},
    onChange:function(h,a){setColor(h,false,true);setAlpha(a,true)}});
  var animationControls=new window.AnimationControls({read:function(){return E.cur==='preview'?null:E.doc},change:changeAnimation,select:selectAnimation,clipboard:frameAction});
  function ents(){return E.p.type==='skin'?SKIN:E.catalog.entries}
  function entry(id){return E.p.type==='skin'?(id==='skin'?SKIN[0]:null):E.catalog.resolve(id)}
  function docSize(e){
    var scale=E.p.type==='skin'?1:(Number(E.p.size)||16)/16;
    return {w:Math.max(1,Math.round(e.w*scale)),h:Math.max(1,Math.round(e.h*scale))};
  }
  function clone(id){return new ImageData(new Uint8ClampedArray(id.data),id.width,id.height)}
  function layerId(){return 'l'+Date.now().toString(36)+Math.random().toString(36).slice(2,8)}
  function makeLayer(name,data,id){var canvas=document.createElement('canvas');canvas.width=data.width;canvas.height=data.height;return {id:id||layerId(),name:name,visible:true,opacity:1,depth:0,mirrorDepth:false,depthMap:new Uint8Array(256),recessMap:new Uint8Array(256),data:data,canvas:canvas,dirty:true}}
  function supportsLayerDepth(d){
    if(!d||E.p.type==='skin'||d.w!==16||d.h!==16||d.layout||d.e.animation)return false;
    return d.e.cat==='block'||MT.reliefItem(d.e);
  }
  function loadLayers(project,id,data){
    var saved=project.textureLayers&&project.textureLayers[id],layers;
    if(!saved)return {layers:[makeLayer('Base',clone(data),'base')],activeLayerId:'base'};
    if(!saved||!Array.isArray(saved.layers)||!saved.layers.length||saved.layers.length>24)throw new Error('This texture has an invalid layer stack.');
    var ids=new Set();
    layers=saved.layers.map(function(item){
      if(!item||typeof item.id!=='string'||!/^l[a-z0-9]{1,32}$|^base$/.test(item.id)||ids.has(item.id)||typeof item.name!=='string'||typeof item.visible!=='boolean'||!Number.isFinite(item.opacity)||item.opacity<0||item.opacity>1||item.depth!==undefined&&(!Number.isFinite(item.depth)||item.depth<0||item.depth>4)||item.mirrorDepth!==undefined&&typeof item.mirrorDepth!=='boolean')throw new Error('This texture has invalid layer settings.');
      ids.add(item.id);
      var pixels=codec.decode(item.pixels,project);
      if(pixels.width!==data.width||pixels.height!==data.height)throw new Error('This texture has layers with mismatched dimensions.');
      if(item.depthMap!==undefined&&(!Array.isArray(item.depthMap)||item.depthMap.length!==256||item.depthMap.some(function(value){return !Number.isInteger(value)||value<0||value>16}))||item.recessMap!==undefined&&(!Array.isArray(item.recessMap)||item.recessMap.length!==256||item.recessMap.some(function(value){return !Number.isInteger(value)||value<0||value>16})))throw new Error('This texture has invalid pixel depth settings.');
      var layer=makeLayer(item.name.slice(0,40),pixels,item.id);layer.visible=item.visible;layer.opacity=item.opacity;layer.depth=item.depth===undefined?0:item.depth;layer.mirrorDepth=!!item.mirrorDepth;if(item.depthMap)layer.depthMap.set(item.depthMap);if(item.recessMap)layer.recessMap.set(item.recessMap);return layer;
    });
    return {layers:layers,activeLayerId:ids.has(saved.activeLayerId)?saved.activeLayerId:layers[0].id};
  }
  function activeLayer(d){return d.layers.find(function(layer){return layer.id===d.activeLayerId})||d.layers[0]}
  function composite(d){
    var width=d.layers[0].data.width,height=d.layers[0].data.height,canvas=d.compositeCanvas||document.createElement('canvas');
    if(canvas.width!==width||canvas.height!==height){canvas.width=width;canvas.height=height}
    d.compositeCanvas=canvas;var ctx=canvas.getContext('2d');ctx.clearRect(0,0,width,height);
    d.layers.forEach(function(layer){
      if(!layer.visible||layer.opacity<=0)return;
      if(layer.data.width!==width||layer.data.height!==height)throw new Error('All layers must use the same texture dimensions.');
      if(!layer.canvas||layer.canvas.width!==width||layer.canvas.height!==height){layer.canvas=document.createElement('canvas');layer.canvas.width=width;layer.canvas.height=height;layer.dirty=true}
      if(layer.dirty){layer.canvas.getContext('2d').putImageData(layer.data,0,0);layer.dirty=false}
      ctx.globalAlpha=layer.opacity;ctx.drawImage(layer.canvas,0,0);
    });
    ctx.globalAlpha=1;return ctx.getImageData(0,0,width,height);
  }
  function saveLayers(d){
    E.p.textureLayers=E.p.textureLayers||{};
    E.p.textureLayers[d.id]={activeLayerId:d.activeLayerId,layers:d.layers.map(function(layer){return {id:layer.id,name:layer.name,visible:layer.visible,opacity:layer.opacity,depth:layer.depth||0,mirrorDepth:!!layer.mirrorDepth,depthMap:Array.from(layer.depthMap),recessMap:Array.from(layer.recessMap),pixels:codec.encode(layer.data)}})};
  }
  function refreshEntry(d){
    d.e=TA.effectiveEntry(d.source,d.animationOverride,d.w,d.h);
    try{d.layout=TA.layout(d.e)}catch(_){d.layout=null}
  }
  function viewRect(d){return d.frameView&&d.layout?TA.frameRect(d.layout,d.frame):{x:0,y:0,w:d.w,h:d.h}}
  function paintRect(d){
    var r=viewRect(d),s=d.selection;if(!s)return r;
    var x=Math.max(r.x,s.x),y=Math.max(r.y,s.y);return {x:x,y:y,w:Math.max(0,Math.min(r.x+r.w,s.x+s.w)-x),h:Math.max(0,Math.min(r.y+r.h,s.y+s.h)-y)};
  }
  function base(e,w,h){
    var cache=BC,key=(e.url||e.src)+':'+w+':'+h;
    if(!cache[key])cache[key]=MT.load(e).then(function(img){
      var cv=document.createElement('canvas');cv.width=w;cv.height=h;
      var ctx=cv.getContext('2d');ctx.imageSmoothingEnabled=false;ctx.drawImage(img,0,0,w,h);
      return ctx.getImageData(0,0,w,h);
    }).catch(function(error){delete cache[key];throw error;});
    return cache[key];
  }
  function dec(edit,project){return codec.decode(edit,project)}
  async function getDoc(id){
    var e=entry(id);if(!e)throw new Error('Texture not found: '+id);
    id=e.id;
    if(E.docs[id]){E.docs[id].used=performance.now();return E.docs[id]}
    if(E.pending[id])return E.pending[id];
    var project=E.p,docs=E.docs,pending=E.pending,size=docSize(e);
    pending[id]=(async function(){
      var data=project.edits[id]?dec(project.edits[id],project):clone(await base(e,size.w,size.h));
      var cv=document.createElement('canvas');cv.width=data.width;cv.height=data.height;
      var ctx=cv.getContext('2d');ctx.putImageData(data,0,0);
      var override=TA.hasOverride(project,id)?TA.copy(project.animations[id]):undefined,view=project.animationView&&project.animationView[id];
      var doc={id:id,source:e,e:e,w:data.width,h:data.height,data:data,animationOverride:override,
        frame:view&&Number.isInteger(view.frame)?view.frame:0,frameView:view?!!view.frames:!!(override!==undefined?override:e.animation),
        undo:[],redo:[],cv:cv,ctx:ctx,zoom:0,panX:0,panY:0,fitMode:true,version:0,used:performance.now()};
      var stack=loadLayers(project,id,data);doc.layers=stack.layers;doc.activeLayerId=stack.activeLayerId;doc.data=composite(doc);ctx.putImageData(doc.data,0,0);
      doc.viewTint=project.tintView&&Object.prototype.hasOwnProperty.call(project.tintView,id)?!!project.tintView[id]:D.set.naturalColors!==false;
      doc.committed=codec.encode(doc.data);doc.committedAnimation=JSON.stringify(override);refreshEntry(doc);return docs[id]=doc;
    })();
    try{return await pending[id]}finally{delete pending[id]}
  }
  function pruneDocs(){
    var ids=Object.keys(E.docs).sort(function(a,b){return E.docs[a].used-E.docs[b].used});
    var total=ids.reduce(function(n,id){return n+E.docs[id].data.data.byteLength},0);
    ids.forEach(function(id){if(total>67108864&&E.docs[id]!==E.doc){total-=E.docs[id].data.data.byteLength;delete E.docs[id]}});
  }
  function drawEnt(cv,e){
    if(!e)return;
    var doc=E.docs[e.id],edit=E.p.edits[e.id],asset=e.url||e.src;
    var viewTint=doc?doc.viewTint:E.p.tintView&&E.p.tintView[e.id]!==undefined?E.p.tintView[e.id]:D.set.naturalColors!==false;
    var animation=doc?doc.animationOverride:TA.hasOverride(E.p,e.id)?E.p.animations[e.id]:undefined;
    var state=thumbnailStates.get(cv),version=doc&&doc.version;
    if(state&&state.asset===asset&&state.doc===doc&&state.version===version&&state.edit===edit&&
      state.animation===animation&&state.viewTint===viewTint&&cv.dataset.textureState!=='error')return;
    thumbnailStates.set(cv,{asset:asset,doc:doc,version:version,edit:edit,animation:animation,viewTint:viewTint});
    try{
      var source=doc&&doc.cv;
      if(!source&&edit){
        var data=dec(edit,E.p);
        source=document.createElement('canvas');source.width=data.width;source.height=data.height;
        source.getContext('2d').putImageData(data,0,0);
      }
      if(source)e=TA.effectiveEntry(e,animation,source.width,source.height);
      MT.draw(cv,Object.assign({},e,{viewTint:viewTint}),source);
    }catch(error){cv.dataset.textureState='error';cv.title=error.message;}
  }

  /* ---------- pixels & tools ---------- */
  function rgba(){var h=E.color;return [parseInt(h.slice(1,3),16),parseInt(h.slice(3,5),16),parseInt(h.slice(5,7),16),Math.round(E.alpha*2.55)]}
  function hex2(n){return ('0'+n.toString(16)).slice(-2)}
  function setPx(x,y,c){var d=E.doc,r=paintRect(d),layer=activeLayer(d);if(x<r.x||y<r.y||x>=r.x+r.w||y>=r.y+r.h)return;var a=layer.data.data,i=(y*d.w+x)*4;a[i]=c[0];a[i+1]=c[1];a[i+2]=c[2];a[i+3]=c[3];layer.dirty=true}
  function apply(x,y){
    var d=E.doc,t=drag.t,r=paintRect(d);if(x<r.x||y<r.y||x>=r.x+r.w||y>=r.y+r.h)return;
    if(t==='eraser')setPx(x,y,[0,0,0,0]);
    else if(t==='light'||t==='dark'){var layer=activeLayer(d),a=layer.data.data,i=(y*d.w+x)*4;if(a[i+3]){var k=t==='light'?1.14:.86;a[i]=Math.min(255,a[i]*k);a[i+1]=Math.min(255,a[i+1]*k);a[i+2]=Math.min(255,a[i+2]*k);layer.dirty=true}}
    else setPx(x,y,rgba());
  }
  function stamp(x,y){
    if(drag.t==='glow'){drag.glow(x,y);return}
    var s=E.size,o=(s-1)>>1;for(var j=0;j<s;j++)for(var i=0;i<s;i++)apply(x-o+i,y-o+j);
  }
  function plot(x,y){
    var d=E.doc,r=viewRect(d);stamp(x,y);
    if(E.mx)stamp(2*r.x+r.w-1-x,y);if(E.my)stamp(x,2*r.y+r.h-1-y);if(E.mx&&E.my)stamp(2*r.x+r.w-1-x,2*r.y+r.h-1-y);
  }
  function line(a,b,skip){
    var x0=a[0],y0=a[1],x1=b[0],y1=b[1],dx=Math.abs(x1-x0),dy=-Math.abs(y1-y0),sx=x0<x1?1:-1,sy=y0<y1?1:-1,er=dx+dy,first=true;
    for(;;){if(!(first&&skip))plot(x0,y0);first=false;if(x0===x1&&y0===y1)break;var e2=2*er;if(e2>=dy){er+=dy;x0+=sx}if(e2<=dx){er+=dx;y0+=sy}}
  }
  function rectShape(a,b,filled){
    var x0=Math.min(a[0],b[0]),x1=Math.max(a[0],b[0]),y0=Math.min(a[1],b[1]),y1=Math.max(a[1],b[1]),x,y;
    for(y=y0;y<=y1;y++)for(x=x0;x<=x1;x++)if(filled||x===x0||x===x1||y===y0||y===y1)plot(x,y);
  }
  function ellipse(a,b,filled){
    var x0=Math.min(a[0],b[0]),x1=Math.max(a[0],b[0]),y0=Math.min(a[1],b[1]),y1=Math.max(a[1],b[1]);
    var rx=(x1-x0+1)/2,ry=(y1-y0+1)/2,cx=(x0+x1)/2,cy=(y0+y1)/2;
    function inside(x,y){return Math.pow((x-cx)/rx,2)+Math.pow((y-cy)/ry,2)<=1}
    for(var y=y0;y<=y1;y++)for(var x=x0;x<=x1;x++)if(inside(x,y)&&(filled||!inside(x-1,y)||!inside(x+1,y)||!inside(x,y-1)||!inside(x,y+1)))plot(x,y);
  }
  function selectArea(a,b){
    var r=viewRect(E.doc),x=Math.max(r.x,Math.min(a[0],b[0])),y=Math.max(r.y,Math.min(a[1],b[1]));
    E.doc.selection={x:x,y:y,w:Math.min(r.x+r.w-1,Math.max(a[0],b[0]))-x+1,h:Math.min(r.y+r.h-1,Math.max(a[1],b[1]))-y+1};sync();ovl();
  }
  function selectionAction(action){
    var d=E.doc;if(!d||E.cur==='preview')return;if(drag)end();
    if(action==='all'){d.selection=Object.assign({},viewRect(d));sync();ovl();return}
    if(action==='none'){d.selection=null;sync();ovl();return}
    var r=paintRect(d);if(!r.w||!r.h)return;
    if(action==='copy'||action==='cut'){
      clipboard=new ImageData(r.w,r.h);
      var source=activeLayer(d).data.data;
      for(var y=0;y<r.h;y++)clipboard.data.set(source.subarray(((r.y+y)*d.w+r.x)*4,((r.y+y)*d.w+r.x+r.w)*4),y*r.w*4);
      CB.toast('Copied '+r.w+'×'+r.h+' pixels. Paste into any open texture.');
      if(action==='copy'){sync();return}
    }
    if(action==='paste'){
      if(!clipboard)return;pushUndo(d);
      for(var y=0;y<Math.min(r.h,clipboard.height);y++)for(var x=0;x<Math.min(r.w,clipboard.width);x++){
        var i=(y*clipboard.width+x)*4;if(clipboard.data[i+3])setPx(r.x+x,r.y+y,clipboard.data.subarray(i,i+4));
      }
    }else{
      pushUndo(d);for(var y=r.y;y<r.y+r.h;y++)for(var x=r.x;x<r.x+r.w;x++)setPx(x,y,[0,0,0,0]);
    }
    redraw();commit(d);ovl();
  }
  function fill(x,y){
    var d=E.doc,w=d.w,h=d.h,layer=activeLayer(d),a=layer.data.data,r=paintRect(d);if(x<r.x||y<r.y||x>=r.x+r.w||y>=r.y+r.h)return;
    var i0=(y*w+x)*4,t=[a[i0],a[i0+1],a[i0+2],a[i0+3]],n=rgba();
    if(t[0]===n[0]&&t[1]===n[1]&&t[2]===n[2]&&t[3]===n[3])return;
    var st=[x,y],seen=new Uint8Array(r.w*r.h);
    while(st.length){
      var cy=st.pop(),cx=st.pop();if(cx<r.x||cy<r.y||cx>=r.x+r.w||cy>=r.y+r.h)continue;
      var k=(cy-r.y)*r.w+cx-r.x;if(seen[k])continue;var i=(cy*w+cx)*4;
      if(a[i]!==t[0]||a[i+1]!==t[1]||a[i+2]!==t[2]||a[i+3]!==t[3])continue;
      seen[k]=1;a[i]=n[0];a[i+1]=n[1];a[i+2]=n[2];a[i+3]=n[3];
      st.push(cx+1,cy,cx-1,cy,cx,cy+1,cx,cy-1);
    }
    layer.dirty=true;
  }
  function pickAt(c){
    var d=E.doc,r=viewRect(d);if(c[0]<r.x||c[1]<r.y||c[0]>=r.x+r.w||c[1]>=r.y+r.h)return;
    var a=d.data.data,i=(c[1]*d.w+c[0])*4;if(!a[i+3])return;
    setColor('#'+hex2(a[i])+hex2(a[i+1])+hex2(a[i+2]),true);
    setAlpha(Math.round(a[i+3]/255*100));
  }
  function checkpoint(d){return {layers:d.layers.map(function(layer){return {id:layer.id,name:layer.name,visible:layer.visible,opacity:layer.opacity,depth:layer.depth||0,mirrorDepth:layer.mirrorDepth,depthMap:new Uint8Array(layer.depthMap),recessMap:new Uint8Array(layer.recessMap),data:clone(layer.data)}}),activeLayerId:d.activeLayerId,animation:TA.copy(d.animationOverride),frame:d.frame,frameView:d.frameView,selection:d.selection&&Object.assign({},d.selection)}}
  function pushUndo(d,quiet){d.undo.push(checkpoint(d));var bytes=d.undo.reduce(function(sum,item){return sum+item.layers.reduce(function(total,layer){return total+layer.data.data.byteLength},0)},0);while(d.undo.length>1&&(d.undo.length>60||bytes>25165824)){var removed=d.undo.shift();bytes-=removed.layers.reduce(function(total,layer){return total+layer.data.data.byteLength},0)}d.redo.length=0;if(!quiet)sync()}
  function restoreCheckpoint(d,item){d.layers=item.layers.map(function(layer){var result=makeLayer(layer.name,layer.data,layer.id);result.visible=layer.visible;result.opacity=layer.opacity;result.depth=layer.depth||0;result.mirrorDepth=!!layer.mirrorDepth;result.depthMap.set(layer.depthMap||[]);result.recessMap.set(layer.recessMap||[]);return result});d.activeLayerId=item.activeLayerId;d.animationOverride=TA.copy(item.animation);d.frame=item.frame;d.frameView=item.frameView;d.selection=item.selection;redraw();setZoom(fitZoom(d),true);commit(d)}
  function redraw(){
    var d=E.doc;d.data=composite(d);d.w=d.data.width;d.h=d.data.height;
    if(d.cv.width!==d.w||d.cv.height!==d.h){d.cv.width=d.w;d.cv.height=d.h}
    refreshEntry(d);var r=viewRect(d),resized=ec.width!==r.w||ec.height!==r.h;
    if(resized){ec.width=r.w;ec.height=r.h}
    d.ctx.putImageData(d.data,0,0);ectx.clearRect(0,0,ec.width,ec.height);ectx.putImageData(d.data,-r.x,-r.y,r.x,r.y,r.w,r.h);d.version++;
    var color=MT.tintColor(d.e);tintCanvas.hidden=!color||!d.viewTint;
    if(!tintCanvas.hidden){tintCanvas.width=ec.width;tintCanvas.height=ec.height;tintCanvas.getContext('2d').putImageData(MT.tintImage(ectx.getImageData(0,0,ec.width,ec.height),color),0,0)}
    if(resized)setZoom(E.zoom);
  }
  function undo(){var d=E.doc;if(!d||!d.undo.length)return;if(drag)end();d.redo.push(checkpoint(d));restoreCheckpoint(d,d.undo.pop())}
  function redo(){var d=E.doc;if(!d||!d.redo.length)return;if(drag)end();d.undo.push(checkpoint(d));restoreCheckpoint(d,d.redo.pop())}
  async function transform(kind){
    var d=E.doc;if(!d)return;
    var token=activeToken;
    if(kind==='reset'){
      var size=docSize(d.source),original=clone(await base(d.source,size.w,size.h));
      if(token!==activeToken||E.doc!==d)return;
      pushUndo(d);d.layers=[makeLayer('Base',original,'base')];d.activeLayerId='base';d.selection=null;d.animationOverride=undefined;d.frame=0;d.frameView=false;redraw();setZoom(fitZoom(d),true);commit(d);return;
    }
    try{
      var result=TA.transformAnimation(d,kind),layerResults=d.layers.map(function(layer){return TA.transformAnimation(Object.assign({},d,{data:layer.data}),kind).data});
      pushUndo(d);
      if(!d.layout&&d.w===16&&d.h===16)d.layers.forEach(function(layer){
        layer.depthMap=TA.transformDepthMap(layer.depthMap,kind);
        layer.recessMap=TA.transformDepthMap(layer.recessMap,kind);
      });
      applyAnimationChange(d,result,layerResults);
    }catch(error){CB.toast(error.message)}
  }
  function applyAnimationChange(d,result,layerResults){
    d.selection=null;
    var previous=viewRect(d);
    if(layerResults)layerResults.forEach(function(data,index){d.layers[index].data=data;d.layers[index].dirty=true});
    else if(result.data){activeLayer(d).data=result.data;activeLayer(d).dirty=true}
    if(Object.prototype.hasOwnProperty.call(result,'animation'))d.animationOverride=TA.copy(result.animation);
    if(result.frame!==undefined)d.frame=result.frame;
    if(result.frameView!==undefined)d.frameView=result.frameView;
    redraw();var next=viewRect(d);if(previous.w!==next.w||previous.h!==next.h)setZoom(fitZoom(d),true);else hud(null);commit(d);
  }
  function changeAnimation(action,value){
    var d=E.doc;if(!d||E.p.type==='skin'||E.cur==='preview')return;if(drag)end();
    try{
      if(action==='toggle'&&!TA.supported(d.e))return;
      if(['toggle','add','paste','remove'].includes(action)&&d.layers.length>1){CB.toast('Merge the texture layers before changing its animation frames.');return}
      var result=TA.change(d,action,value);if(!result){animationControls.refresh();return}pushUndo(d);applyAnimationChange(d,result,result.data?[result.data]:null)
    }
    catch(error){CB.toast(error.message);animationControls.refresh()}
  }
  function frameAction(action) {
    var d=E.doc;if(!d||!d.layout||E.cur==='preview')return;
    if(drag)end();
    if(action==='copy'||action==='cut') {
      if(action==='cut'&&d.layout.steps.length<=1){CB.toast('Keep at least one animation frame.');return}
      frameClipboard=TA.copyFrame(d);
      CB.toast('Frame copied, including its duration. Paste to insert a new frame.');
      if(action==='cut')changeAnimation('remove');
    } else if(action==='paste') {
      if(!frameClipboard){CB.toast('Copy an animation frame first.');return}
      changeAnimation('paste',frameClipboard);
    } else if(action==='duplicate')changeAnimation('add');
    else if(action==='remove') {
      if(d.layout.steps.length<=1){CB.toast('Keep at least one animation frame.');return}
      changeAnimation('remove');
    }
  }
  function selectAnimation(frame,frameView){
    var d=E.doc;if(!d||!d.layout)return;if(drag)end();
    d.selection=null;var changedView=d.frameView!==frameView;if(frame!=null)d.frame=Math.max(0,Math.min(d.layout.steps.length-1,frame));d.frameView=frameView;
    redraw();if(changedView)setZoom(fitZoom(d),true);else setZoom(E.zoom);sync();persist();
  }
  function commit(d,refreshLayers){
    var p=E.p,now=Date.now();
    var encoded=codec.encode(d.data),old=d.committed,animation=JSON.stringify(d.animationOverride);
    var changed=!old||old.w!==encoded.w||old.h!==encoded.h||old.pixels!==encoded.pixels||d.committedAnimation!==animation;
    d.committed=encoded;d.committedAnimation=animation;
    p.edits[d.id]=encoded;p.edited=now;p.open=E.open.slice();p.cur=E.cur;p.last=E.last;
    saveLayers(d);
    if(d.animationOverride!==undefined){p.animations=p.animations||{};p.animations[d.id]=TA.copy(d.animationOverride)}else if(p.animations)delete p.animations[d.id];
    rememberAnimationView(d);
    d.ctx.putImageData(d.data,0,0);
    var t=document.createElement('canvas');t.width=t.height=16;var c=t.getContext('2d');c.imageSmoothingEnabled=false;
    if(p.type==='skin')c.drawImage(d.cv,8,8,8,8,0,0,16,16);
    else{var f=MT.frame(d.e,0,d.w,d.h),scale=Math.min(16/f.w,16/f.h);c.drawImage(d.cv,f.x,f.y,f.w,f.h,(16-f.w*scale)/2,(16-f.h*scale)/2,f.w*scale,f.h*scale)}
    p.thumb=t.toDataURL();
    p.thumbTexture=d.id;
    if(changed)CB.recordTextureEdit(p,d.id);
    var saved=CB.save();sync(refreshLayers);renderTabs();renderLeft();
    if(E.cur==='preview')buildPreview();
    return saved;
  }
  function paintSwatch(){
    var values=[1,3,5].map(function(i){return parseInt(E.color.slice(i,i+2),16)});
    $('#edCol span').style.backgroundColor='rgba('+values.join(',')+','+E.alpha/100+')';
  }
  function setColor(h,fromPick,fromChooser){
    E.color=h.toLowerCase();$('#edHex').value=E.color.toUpperCase();paintSwatch();
    $$('.cw',ed).forEach(function(b){b.setAttribute('aria-pressed',b.dataset.c.toLowerCase()===E.color)});
    if(picker&&!fromChooser)picker.set(E.color,E.alpha);
  }
  function setAlpha(a,fromChooser){
    E.alpha=Math.max(0,Math.min(100,Number(a)));$('#edAlpha').value=E.alpha;$('#edAlphaValue').value=Math.round(E.alpha)+'%';paintSwatch();
    if(picker&&!fromChooser)picker.set(E.color,E.alpha);
  }
  function pushRecent(){
    var r=D.set.recent||(D.set.recent=[]),c=E.color;
    var i=r.indexOf(c);if(i>-1)r.splice(i,1);r.unshift(c);if(r.length>10)r.length=10;renderPal();
  }

  /* ---------- canvas events ---------- */
  function cellAt(e){var r=ec.getBoundingClientRect(),d=E.doc,b=viewRect(d);return [Math.max(b.x,Math.min(b.x+b.w-1,b.x+Math.floor((e.clientX-r.left)/r.width*b.w))),Math.max(b.y,Math.min(b.y+b.h-1,b.y+Math.floor((e.clientY-r.top)/r.height*b.h)))]}
  function hud(c){
    var d=E.doc;if(!d)return;var r=viewRect(d),inb=c&&c[0]>=r.x&&c[1]>=r.y&&c[0]<r.x+r.w&&c[1]<r.y+r.h;
    $('#edHud').textContent=inb?'Pixel '+(c[0]-r.x)+', '+(c[1]-r.y):r.w+' × '+r.h+' pixels';
  }
  ec.addEventListener('pointerdown',function(e){
    if(!E.doc||e.button>0||E.hand)return;
    ec.focus({preventScroll:true});
    var d=E.doc,c=cellAt(e),t=e.altKey?'pick':E.tool;
    try{ec.setPointerCapture(e.pointerId)}catch(_){}
    if(t==='pick'){pickAt(c);drag={t:'pick'};return}
    if(t==='select'){drag={t:t,s:c,l:c};selectArea(c,c);return}
    if(t==='glow'&&!E.alpha)return;
    pushUndo(d);drag={t:t,s:c,l:c};
    if(t==='glow'){
      var layer=activeLayer(d), previous=d.undo[d.undo.length-1];
      var original=previous.layers.find(function(item){return item.id===layer.id}).data;
      var glow=window.GlowBrush.stroke(layer.data,original,paintRect(d),rgba(),E.size);
      drag.glow=function(x,y){if(glow(x,y))layer.dirty=true;};
    }
    if(t==='fill'){fill(c[0],c[1])}
    else if(t==='line'||t==='rect'||t==='ellipse'){drag.snap=new Uint8ClampedArray(activeLayer(d).data.data);if(t==='line')line(c,c);else if(t==='ellipse')ellipse(c,c,e.shiftKey);else rectShape(c,c,e.shiftKey)}
    else plot(c[0],c[1]);
    redraw();
    if(t==='fill')end();
  });
  ec.addEventListener('pointermove',function(e){
    if(!E.doc)return;
    var c=cellAt(e);hover=c;hud(c);
    if(drag){
      var d=E.doc;
      if(drag.t==='pick')pickAt(c);
      else if(drag.t==='select'){selectArea(drag.s,c)}
      else if(drag.t==='line'||drag.t==='rect'||drag.t==='ellipse'){var layer=activeLayer(d);layer.data.data.set(drag.snap);layer.dirty=true;if(drag.t==='line')line(drag.s,c);else if(drag.t==='ellipse')ellipse(drag.s,c,e.shiftKey);else rectShape(drag.s,c,e.shiftKey);redraw()}
      else if(c[0]!==drag.l[0]||c[1]!==drag.l[1]){line(drag.l,c,true);drag.l=c;redraw()}
    }
    ovl();
  });
  function end(){if(!drag)return;var finished=drag,t=finished.t;drag=null;if(t==='pick'||t==='select')return;pushRecent();commit(E.doc)}
  ec.addEventListener('pointerup',end);ec.addEventListener('pointercancel',end);
  ec.addEventListener('pointerleave',function(){hover=null;ovl();hud(null)});
  var area=$('#edArea');
  area.addEventListener('pointerdown',function(e){
    if(!E.doc||!(E.hand&&e.button===0||e.button===1)||e.target.closest('button'))return;
    area.focus({preventScroll:true});
    e.preventDefault();e.stopPropagation();
    var d=E.doc;panning={id:e.pointerId,x:e.clientX,y:e.clientY,panX:d.panX||0,panY:d.panY||0};
    area.setPointerCapture(e.pointerId);area.classList.add('is-panning');
  },true);
  area.addEventListener('pointermove',function(e){if(panning&&panning.id===e.pointerId){var d=E.doc;d.panX=panning.panX+e.clientX-panning.x;d.panY=panning.panY+e.clientY-panning.y;wrap.style.transform='translate3d('+d.panX+'px,'+d.panY+'px,0)';}});
  function endPan(){if(!panning)return;var id=panning.id;panning=null;area.classList.remove('is-panning');if(area.hasPointerCapture(id))area.releasePointerCapture(id);}
  area.addEventListener('pointerup',endPan);area.addEventListener('pointercancel',endPan);area.addEventListener('lostpointercapture',endPan);window.addEventListener('blur',endPan);
  area.addEventListener('wheel',function(e){
    if(!E.doc)return;e.preventDefault();
    if(E.hand){area.scrollLeft+=e.deltaX;area.scrollTop+=e.deltaY;return;}
    if(e.shiftKey){area.scrollLeft+=e.deltaX||e.deltaY;return;}
    var before=ec.getBoundingClientRect(),x=(e.clientX-before.left)/before.width,y=(e.clientY-before.top)/before.height;
    setZoom(E.zoom*(e.deltaY<0?1.15:1/1.15),false);
    var after=ec.getBoundingClientRect();area.scrollLeft+=after.left+x*after.width-e.clientX;area.scrollTop+=after.top+y*after.height-e.clientY;
  },{passive:false});

  /* ---------- view ---------- */
  var UV=[['Head',0,0,32,16],['Body',16,16,24,16],['R leg',0,16,16,16],['R arm',40,16,16,16],['L leg',16,48,16,16],['L arm',32,48,16,16]],FR=[[8,8,8,8],[20,20,8,12],[44,20,4,12],[4,20,4,12],[20,52,4,12],[36,52,4,12]];
  function ovl(){
    var d=E.doc;octx.clearRect(0,0,eo.width,eo.height);if(!d)return;var z=E.zoom,r=viewRect(d);
    if(d.selection){var s=d.selection;octx.lineWidth=2;octx.strokeStyle='#172610';octx.strokeRect((s.x-r.x)*z+1,(s.y-r.y)*z+1,s.w*z-2,s.h*z-2);octx.setLineDash([5,4]);octx.strokeStyle='#fff';octx.strokeRect((s.x-r.x)*z+1,(s.y-r.y)*z+1,s.w*z-2,s.h*z-2);octx.setLineDash([])}
    if(E.p.type==='skin'&&E.uv){
      octx.lineWidth=2;octx.strokeStyle='rgba(79,138,28,.95)';octx.fillStyle='rgba(20,30,10,.85)';octx.font='700 12px sans-serif';
      UV.forEach(function(u){octx.strokeRect(u[1]*z+1,u[2]*z+1,u[3]*z-2,u[4]*z-2);octx.fillText(u[0],u[1]*z+6,u[2]*z+16)});
      octx.setLineDash([5,4]);octx.strokeStyle='rgba(255,255,255,.95)';
      FR.forEach(function(f){octx.strokeRect(f[0]*z+1,f[1]*z+1,f[2]*z-2,f[3]*z-2)});octx.setLineDash([]);
    }
    if(hover&&E.tool!=='fill'&&hover[0]>=r.x&&hover[1]>=r.y&&hover[0]<r.x+r.w&&hover[1]<r.y+r.h){
      if(E.tool==='glow'){
        octx.beginPath();
        octx.arc((hover[0]-r.x+.5)*z,(hover[1]-r.y+.5)*z,window.GlowBrush.radius(E.size)*z,0,2*Math.PI);
        octx.lineWidth=3;octx.strokeStyle='rgba(0,0,0,.85)';octx.stroke();
        octx.lineWidth=1;octx.strokeStyle='rgba(255,255,255,.9)';octx.stroke();
      }else{
        var s=E.size,o=(s-1)>>1;octx.lineWidth=2;octx.strokeStyle='rgba(0,0,0,.85)';octx.strokeRect((hover[0]-r.x-o)*z+1,(hover[1]-r.y-o)*z+1,s*z-2,s*z-2);
        octx.strokeStyle='rgba(255,255,255,.9)';octx.lineWidth=1;octx.strokeRect((hover[0]-r.x-o)*z+2,(hover[1]-r.y-o)*z+2,s*z-4,s*z-4);
      }
    }
  }
  function fitZoom(d){var a=$('#edArea'),r=viewRect(d),style=getComputedStyle(a),x=parseFloat(style.paddingLeft)+parseFloat(style.paddingRight),y=parseFloat(style.paddingTop)+parseFloat(style.paddingBottom),z=Math.min((a.clientWidth-x)/r.w,(a.clientHeight-y)/r.h,48);return Math.max(.125,z>=1?Math.floor(z):Math.floor(z*8)/8)}
  function fitViewport(){if(E.doc&&E.doc.fitMode&&!E.loading&&E.cur!=='preview'&&!ed.classList.contains('resizing'))setZoom(fitZoom(E.doc));}
  var fitFrame=0;
  if(window.ResizeObserver)new ResizeObserver(function(){if(!fitFrame)fitFrame=requestAnimationFrame(function(){fitFrame=0;fitViewport()})}).observe(area);
  function setZoom(z,fitMode){
    var d=E.doc;if(!d)return;z=Math.max(.125,Math.min(48,Math.round(z*8)/8));E.zoom=z;d.zoom=z;
    if(fitMode!==undefined)d.fitMode=fitMode;
    var r=viewRect(d),wd=r.w*z,ht=r.h*z;
    ec.style.width=wd+'px';ec.style.height=ht+'px';eo.width=wd;eo.height=ht;eo.style.width=wd+'px';eo.style.height=ht+'px';
    tintCanvas.style.width=wd+'px';tintCanvas.style.height=ht+'px';
    wrap.style.setProperty('--z',z+'px');wrap.style.transform='translate3d('+(d.panX||0)+'px,'+(d.panY||0)+'px,0)';wrap.classList.toggle('nogrid',!E.grid||z<6);
    $('#edZoom').value=z;$('#canvasZoomValue').textContent=Math.round(z*100)+'%';
    $('#canvasZoomOut').disabled=z<=.125;$('#canvasZoomIn').disabled=z>=48;
    hud(null);ovl();
  }

  /* ---------- left list ---------- */
  function list(){return MT.search(ents(),E.q).filter(function(e){return MT.within(e,E.cat)})}
  function pageForTexture(id){
    var index=list().findIndex(function(entry){return entry.id===id;});
    return index<0?0:Math.floor(index/TEXTURES_PER_PAGE);
  }
  function renderLeft(){
    var skin=E.p.type==='skin';
    $('#edCat').hidden=skin;
    $('#edFolders').hidden=skin;
    $('#edCat').value=E.cat.split('/')[0];
    var nav=E.catalog.navigation(E.cat);
    if($('#edFolders').innerHTML!==nav)$('#edFolders').innerHTML=nav;
    var all=list(),pages=Math.max(1,Math.ceil(all.length/TEXTURES_PER_PAGE));
    E.page=Math.max(0,Math.min(E.page,pages-1));
    var items=all.slice(E.page*TEXTURES_PER_PAGE,(E.page+1)*TEXTURES_PER_PAGE),grid=$('#edGrid');
    var pageKey=JSON.stringify([E.p.id,items.map(function(entry){return entry.id;})]);
    var changed=grid.dataset.texturePage!==pageKey;
    if(changed){
      grid.dataset.texturePage=pageKey;
      grid.innerHTML=items.map(function(entry){
        return '<button class="tx" type="button" data-id="'+esc(entry.id)+'" title="'+esc(entry.src)+'">'+
          '<span class="texture-thumb"><canvas data-id="'+esc(entry.id)+'" aria-hidden="true"></canvas></span>'+
          '<span class="texture-row-text"><b>'+esc(entry.n)+'</b><small></small></span>'+
          '<span class="texture-edited" title="Edited texture" aria-label="Edited texture" hidden></span></button>';
      }).join('')||'<div class="texture-no-results">No textures match in this folder.</div>';
      grid.scrollTop=0;
    }
    $$('.tx',grid).forEach(function(button,index){
      var entry=items[index],doc=E.docs[entry.id],edit=E.p.edits[entry.id],active=(E.cur==='preview'?E.last:E.cur)===entry.id;
      var width=doc?doc.w:edit&&edit.w||entry.w,height=doc?doc.h:edit&&edit.h||entry.h;
      var animation=doc?doc.layout:TA.hasOverride(E.p,entry.id)?E.p.animations[entry.id]:entry.animation;
      var meta=width+' × '+height+(animation?' · Animated':'');
      button.setAttribute('aria-pressed',String(active));
      button.querySelector('.texture-edited').hidden=!edit;
      var label=button.querySelector('small');
      if(label.textContent!==meta)label.textContent=meta;
      drawEnt(button.querySelector('canvas'),entry);
      if(changed&&active)grid.scrollTop=Math.max(0,button.offsetTop-grid.clientHeight/2);
    });
    $('#edCount').textContent=all.length.toLocaleString()+(all.length===1?' texture':' textures');
    var h='<button class="pgb" type="button" data-pg="'+(E.page-1)+'" aria-label="Previous page" aria-keyshortcuts="," title="Previous page · ,"'+(E.page===0?' disabled':'')+'>'+ic('chevl')+'</button>';
    var st=Math.max(0,Math.min(E.page-2,pages-5)),en=Math.min(pages,st+5);
    for(var i=st;i<en;i++)h+='<button class="pgb" type="button" data-pg="'+i+'" aria-current="'+(i===E.page)+'">'+(i+1)+'</button>';
    h+='<button class="pgb" type="button" data-pg="'+(E.page+1)+'" aria-label="Next page" aria-keyshortcuts="." title="Next page · ."'+(E.page>=pages-1?' disabled':'')+'>'+ic('chevr')+'</button>';
    var pager=$('#edPager');if(pager.innerHTML!==h)pager.innerHTML=h;
    pager.hidden=pages<=1;
  }

  /* ---------- tabs ---------- */
  var textureTabs=$('#textureTabs'),previewTab=$('#previewTab');
  function revealTextureTab(tab){
    if(!tab||!textureTabs.clientWidth)return;
    var row=tab.parentElement,left=row.offsetLeft,right=left+row.offsetWidth;
    if(left<textureTabs.scrollLeft)textureTabs.scrollLeft=left;
    else if(right>textureTabs.scrollLeft+textureTabs.clientWidth)textureTabs.scrollLeft=right-textureTabs.clientWidth;
  }
  if(window.ResizeObserver)new ResizeObserver(function(){
    revealTextureTab($('[aria-selected="true"]',textureTabs));
  }).observe(textureTabs);
  function renderTabs(){
    var previous=$('[aria-selected="true"]',textureTabs),selected=null,restoreFocus=false;
    var rows=new Map(Array.from(textureTabs.children,function(row){return [row.firstElementChild.dataset.id,row]}));
    E.open.forEach(function(id){
      var e=entry(id),row=rows.get(id);
      if(!row){
        row=document.createElement('div');row.className='texture-tab';row.setAttribute('role','presentation');
        row.innerHTML='<button class="tab" type="button" role="tab" data-id="'+esc(id)+'" title="'+esc(e.src)+'">'+
          '<canvas aria-hidden="true"></canvas><span>'+esc(e.n)+'</span></button>'+
          '<button class="tab-close" type="button" aria-label="Close '+esc(e.n)+'" data-x="'+esc(id)+'">'+ic('close')+'</button>';
        textureTabs.append(row);
      }
      rows.delete(id);
      var tab=row.firstElementChild,active=E.cur===id;
      tab.setAttribute('aria-selected',String(active));
      if(active)selected=tab;
      drawEnt(tab.firstElementChild,e);
    });
    rows.forEach(function(row){
      if(row.contains(document.activeElement))restoreFocus=true;
      row.remove();
    });
    previewTab.setAttribute('aria-selected',String(E.cur==='preview'));
    if(selected!==previous||restoreFocus)revealTextureTab(selected);
    if(restoreFocus)(selected||previewTab).focus({preventScroll:true});
  }
  function rememberAnimationView(d){if(!d)return;E.p.animationView=E.p.animationView||{};E.p.animationView[d.id]={frame:d.frame,frames:d.frameView}}
  function persist(){rememberAnimationView(E.doc);E.p.open=E.open.slice();E.p.cur=E.cur;E.p.last=E.last;E.p.folder=E.cat;CB.save()}
  async function activate(id){
    picker.close(false);
    if(id&&id!=='preview'){var e=entry(id);if(!e)return;id=e.id}
    if(E.faceModel&&id&&id!=='preview'&&!Object.values(E.faceModel.faces).some(function(f){return f.id===id||f.overlay===id}))E.faceModel=null;
    if(drag)end();
    rememberAnimationView(E.doc);var token=++activeToken;preview.stop();animationControls.stop();
    E.cur=id;if(id&&id!=='preview')E.last=id;
    E.doc=null;
    var pv=id==='preview';
    if(pv){ed.classList.remove('l-open','r-open');$('#pvW').innerHTML='';$('#pvT').textContent='Loading preview…'}
    $('#edPv').classList.toggle('on',pv);
    syncPreviewSky();
    $('#edArea').style.display='none';$('#edHud').style.display='none';
    $('#edEmpty').style.display=pv?'none':'flex';
    $('#edEmpty b').textContent=id?'Loading texture…':'No texture open';
    $('#edEmpty span').textContent=id?'': 'Pick one from the list on the left, or search for it above.';
    $('#edRight').classList.add('off');$('#faceBar').hidden=true;$('#edRetry').hidden=true;
    persist();renderTabs();renderLeft();sync();
    var target=pv?E.last:id;
    if(!target){if(pv){$('#pvW').innerHTML='';$('#pvT').textContent='Open a texture to preview it'}return}
    try{
      var d=await getDoc(target);if(token!==activeToken)return;
      E.doc=d;$('#edPath').textContent=d.e.src;$('#edPath').title=d.e.src+' · '+d.w+'×'+d.h;
      if(pv){await buildPreview();Motion.surface($('#edPv'))}
      else{
        $('#edEmpty').style.display='none';$('#edArea').style.display='';$('#edHud').style.display='';
        $('#edRight').classList.remove('off');var preferredZoom=d.zoom;redraw();setZoom(d.fitMode?fitZoom(d):preferredZoom||fitZoom(d));
        renderFaceBar(d);
      }
      sync();pruneDocs();
    }catch(err){
      if(token!==activeToken)return;
      if(pv)$('#pvT').textContent=err.message;
      else{$('#edEmpty b').textContent='Could not load texture';$('#edEmpty span').textContent=err.message;$('#edRetry').hidden=false;}
    }
  }
  function openTex(id,keepModel){var e=entry(id);if(!e)return;if(!keepModel)E.faceModel=null;id=e.id;ed.classList.remove('l-open','r-open');if(E.open.indexOf(id)<0)E.open.push(id);activate(id)}
  function closeTab(id){
    var i=E.open.indexOf(id);if(i<0)return;E.open.splice(i,1);
    var n=E.open[i]||E.open[i-1]||null;if(E.last===id)E.last=n;if(E.cur===id)activate(n);else if(E.cur==='preview')activate('preview');else{persist();renderTabs()}
  }

  /* ---------- 3D preview ---------- */
  var FACE_LABELS={top:'Top',front:'Front',right:'Right',back:'Back',left:'Left',bottom:'Bottom'};
  function blockFaceGroups(model){
    var groups=new Map();
    Object.keys(FACE_LABELS).forEach(function(face){
      var id=model.faces[face].id,group=groups.get(id);
      if(!group){group={id:id,faces:[]};groups.set(id,group);}
      group.faces.push(face);
    });
    groups.forEach(function(group){
      var sides=group.faces.length>1&&group.faces.every(function(face){return face!=='top'&&face!=='bottom';});
      group.face=sides?'sides':group.faces[0];
      group.label=group.faces.length===6?'All faces':sides?'Sides':group.faces.map(function(face){return FACE_LABELS[face];}).join(' / ');
    });
    Object.values(model.faces).forEach(function(material){
      if(material.overlay&&!groups.has(material.overlay))groups.set(material.overlay,{id:material.overlay,face:'overlay',label:'Side overlay'});
    });
    return Array.from(groups.values());
  }
  function renderFaceBar(doc){
    var bar=$('#faceBar');
    if(doc.e.cat!=='block'||MT.blockPreviewKind(doc.e)!=='box'){bar.hidden=true;return;}
    var model=E.faceModel||MT.blockModel(doc.e,E.catalog),groups=blockFaceGroups(model);
    bar.hidden=groups.length<2||!groups.some(function(group){return group.id===doc.id;});
    if(bar.hidden)return;
    bar.innerHTML=groups.map(function(group){
      return '<button class="canvas-control" type="button" data-face="'+group.face+'" data-face-texture="'+esc(group.id)+
        '" aria-pressed="'+(group.id===doc.id)+'" title="'+esc(entry(group.id).n)+'">'+group.label+'</button>';
    }).join('');
  }
  function renderTextureGuide(doc){
    var guide=$('#textureGuide');guide.hidden=!doc;
    if(!doc)return;
    var hint='Keep the image layout in place. This preview shows the texture sheet.';
    if(E.p.type==='skin'){
      hint='Use Skin guide in the right sidebar to see the head, body, and limbs.';
    }else if(/^entity\/player\/(wide|slim)\//.test(doc.e.textureId||doc.id)){
      hint='Each region maps to a part of the player model. Check the placement in 3D preview.';
    }else if(doc.layout){
      hint='Paint one frame at a time. Open Frames to preview the sequence and change timing.';
    }else if(doc.e.cat==='item'){
      hint='Transparent pixels shape the item’s outline. Use 3D preview to check its front, back, and edges.';
    }else if(doc.e.cat==='block'){
      var shape=MT.blockPreviewKind(doc.e);
      if(shape==='box'){
        var model=E.faceModel||MT.blockModel(doc.e,E.catalog);
        var group=blockFaceGroups(model).find(function(group){return group.id===doc.id;});
        if(group)hint=group.label==='All faces'?'All faces share this texture in the preview.':
          group.face==='overlay'?'This transparent overlay is drawn over the side faces.':
          'Preview placement · '+group.label+'. Use the face buttons beside the canvas to open a related texture.';
        var crop=group&&group.faces&&model.faces[group.faces[0]].uv;
        if(crop&&crop[1]>0){
          var padding=Math.round(crop[1]*doc.h/16);
          if(padding)hint+=' The first '+padding+(padding===1?' pixel row sits':' pixel rows sit')+' above this face.';
        }
      }else if(shape==='cross'){
        hint='This preview crosses two copies of the texture. Keep the background transparent.';
      }else if(shape==='crop'||shape==='seagrass'){
        hint='This texture appears on four inset planes. Keep the background transparent.';
      }else hint='This preview shows a flat surface. Paint within the existing shape to preserve its outline.';
    }
    $('#guideName').textContent=doc.e.n;
    $('#guideSize').textContent=doc.w+' × '+doc.h+' px'+(doc.layout?' · '+doc.layout.steps.length+' frames':'');
    $('#guideHint').textContent=hint;
    $('#guidePreview').hidden=E.cur==='preview';
  }
  function buildPreview(){
    if(E.doc.e.cat==='block'&&!E.faceModel)E.faceModel=MT.blockModel(E.doc.e,E.catalog);
    return preview.build(E.doc,E.p.type==='skin',Motion.reduced(),E.faceModel);
  }
  function syncPreviewSky(){
    var project=E.p,control=$('#pvSkyToggle');
    var sky=E.cur==='preview'&&project&&project.type==='pack'&&project.sky;
    var enabled=!!sky&&project.skyPreview!==false;
    control.hidden=!sky;control.setAttribute('aria-pressed',String(enabled));
    preview.setSky(enabled?sky.assetId:null).catch(function(error){
      if(E.p!==project||E.cur!=='preview')return;
      control.setAttribute('aria-pressed','false');CB.toast(error.message);
    });
  }

  /* ---------- search ---------- */
  function renderRes(){
    var q=$('#edQ').value.trim(),box=$('#edRes');
    if(!q){box.classList.remove('on');E.res=[];E.ri=0;return}
    E.res=MT.search(ents(),q).slice(0,8);if(E.ri>=E.res.length)E.ri=0;
    box.innerHTML=E.res.length?E.res.map(function(e,i){return '<button class="rs'+(i===E.ri?' on':'')+'" type="button" data-id="'+e.id+'"><canvas data-id="'+e.id+'"></canvas><span>'+esc(e.n)+'</span><small>'+esc(e.folder)+'/</small></button>'}).join(''):'<div class="rs none">No textures match</div>';
    box.classList.add('on');$$('canvas[data-id]',box).forEach(function(cv){drawEnt(cv,entry(cv.dataset.id))});
  }
  function pickRes(id,keepModel){
    $('#edQ').value='';E.q='';E.cat=entry(id).folder;renderRes();
    E.page=pageForTexture(id);
    openTex(id,keepModel);
  }
  $('#edQ').addEventListener('input',function(){E.q=this.value;E.page=0;E.ri=0;renderLeft();renderRes()});
  $('#edQ').addEventListener('keydown',function(e){
    if(e.key==='ArrowDown'){e.preventDefault();E.ri=Math.max(0,Math.min(E.res.length-1,E.ri+1));renderRes()}
    else if(e.key==='ArrowUp'){e.preventDefault();E.ri=Math.max(0,E.ri-1);renderRes()}
    else if(e.key==='Enter'){if(E.res[E.ri])pickRes(E.res[E.ri].id)}
    else if(e.key==='Escape'){this.value='';E.q='';E.page=0;renderLeft();renderRes();this.blur()}
  });
  $('#edQ').addEventListener('blur',function(){setTimeout(function(){$('#edRes').classList.remove('on')},160)});
  $('#edQ').addEventListener('focus',renderRes);
  $('#edRes').addEventListener('mousedown',function(e){e.preventDefault()});
  $('#edRes').addEventListener('click',function(e){var b=e.target.closest('.rs[data-id]');if(b)pickRes(b.dataset.id)});

  /* ---------- panels ---------- */
  var DEF=['#000000','#1D1D21','#474F52','#9D9D97','#F9FFFE','#B02E26','#F9801D','#FED83D','#80C71F','#5E7C16','#3AB3DA','#3C44AA','#8932B8','#C74EBD','#F38BAA','#835432'];
  function cw(c){return '<button class="cw" type="button" data-c="'+c+'" aria-label="'+c+'" aria-pressed="'+(c.toLowerCase()===E.color)+'" style="background:'+c+'"></button>'}
  function renderPal(){
    var pr=DEF;
    $('#edPal').innerHTML=pr.map(cw).join('');
    var r=D.set.recent||[];$('#edRec').innerHTML=r.length?r.map(cw).join(''):'<span class="mu" style="font-size:12px">Colors you use show up here.</span>';
  }
  function textureColors(){
    var d=E.doc,root=$('#texturePalette');if(!d){root.innerHTML='';return}
    var r=viewRect(d),view=r.x+':'+r.y+':'+r.w+':'+r.h;
    if(d.paletteVersion!==d.version||d.paletteView!==view){
      var counts=new Map(),data=d.data.data;
      for(var y=r.y;y<r.y+r.h;y++)for(var x=r.x;x<r.x+r.w;x++){var i=(y*d.w+x)*4;if(data[i+3]){var key=data[i]+','+data[i+1]+','+data[i+2]+','+data[i+3];counts.set(key,(counts.get(key)||0)+1)}}
      d.palette=Array.from(counts.entries()).sort(function(a,b){return b[1]-a[1]}).map(function(item){return item[0].split(',').map(Number)});d.paletteVersion=d.version;d.paletteView=view;d.palettePage=0;
    }
    var page=d.palettePage||0,values=d.palette.slice(page*PALETTE_PAGE,(page+1)*PALETTE_PAGE);
    $('#textureColorCount').textContent='· '+d.palette.length;
    root.innerHTML=values.length?values.map(function(color){var hex='#'+hex2(color[0])+hex2(color[1])+hex2(color[2]),alpha=color[3]/255;return '<button class="texture-color" type="button" data-texture-color="'+hex+'" data-alpha="'+color[3]+'" aria-label="Use '+hex.toUpperCase()+' at '+Math.round(alpha*100)+'% opacity" title="'+hex.toUpperCase()+' · '+Math.round(alpha*100)+'%"><span style="background:rgba('+color.slice(0,3).join(',')+','+alpha+')"></span></button>'}).join(''):'<span class="mu" style="font-size:11px">No colors yet.</span>';
    var more=$('#texturePaletteMore');more.hidden=d.palette.length<=PALETTE_PAGE;more.textContent='More colors · '+(page+1)+' / '+Math.ceil(d.palette.length/PALETTE_PAGE);
  }
  var depthScale=1000,depthStep=1/depthScale,depthInputs='[data-layer-depth],[data-layer-depth-value]';
  function renderLayers(){
    var root=$('#textureLayers'),d=E.doc;
    if(!d){root.innerHTML='';$('#layerAdd').disabled=$('#layerDuplicate').disabled=$('#layerMerge').disabled=true;return}
    root.innerHTML=d.layers.slice().reverse().map(function(layer,reverseIndex){
      var index=d.layers.length-1-reverseIndex,id=esc(layer.id);
      return '<div class="layer-row" role="listitem" data-layer-row="'+id+'" aria-current="'+(layer.id===d.activeLayerId)+'">'+
        '<div class="layer-row-title"><button class="layer-select" type="button" data-layer-select="'+id+'" aria-label="Edit '+esc(layer.name)+'">'+esc(layer.name)+'</button>'+
        '<button class="layer-icon" type="button" data-layer-visibility="'+id+'" aria-pressed="'+layer.visible+'" aria-label="'+(layer.visible?'Hide':'Show')+' '+esc(layer.name)+'">'+(layer.visible?'◉':'○')+'</button>'+
        '<button class="layer-icon" type="button" data-layer-up="'+id+'" aria-label="Move '+esc(layer.name)+' up"'+(index===d.layers.length-1?' disabled':'')+'>↑</button>'+
        '<button class="layer-icon" type="button" data-layer-down="'+id+'" aria-label="Move '+esc(layer.name)+' down"'+(index===0?' disabled':'')+'>↓</button>'+
        '<button class="layer-icon" type="button" data-layer-delete="'+id+'" aria-label="Delete '+esc(layer.name)+'"'+(d.layers.length===1?' disabled':'')+'>×</button></div>'+
        '<input class="layer-name" data-layer-name="'+id+'" maxlength="40" aria-label="Layer name" value="'+esc(layer.name)+'">'+
        '<label class="layer-opacity">Opacity <input type="range" min="0" max="100" value="'+Math.round(layer.opacity*100)+'" data-layer-opacity="'+id+'" aria-label="'+esc(layer.name)+' opacity"><output>'+Math.round(layer.opacity*100)+'%</output></label>'+
        (supportsLayerDepth(d)?'<div class="layer-opacity layer-depth"><label for="layer-depth-'+id+'">3D depth</label>'+
          '<input id="layer-depth-'+id+'" type="range" min="0" max="4" step="'+depthStep+'" value="'+(layer.depth||0)+'" data-layer-depth="'+id+'" aria-label="'+esc(layer.name)+' 3D depth">'+
          '<label class="layer-depth-number"><input class="pack-input" type="number" inputmode="decimal" min="0" max="4" step="'+depthStep+'" value="'+(layer.depth||0)+'" data-layer-depth-value="'+id+'" aria-label="'+esc(layer.name)+' exact 3D depth in pixels"><span aria-hidden="true">px</span></label></div>'+
          '<label class="layer-mirror"><input type="checkbox" data-layer-mirror="'+id+'"'+(layer.mirrorDepth?' checked':'')+' aria-label="'+esc(layer.name)+' mirror raised depth"> Mirror raised depth</label>':'')+'</div>';
    }).join('');
    $('#layerAdd').disabled=d.layers.length>=24;
    $('#layerDuplicate').disabled=d.layers.length>=24;
    $('#layerMerge').disabled=d.layers.length<2;
  }
  function updateLayerDepth(d,target){
    var id=target.dataset.layerDepth||target.dataset.layerDepthValue;
    var layer=d.layers.find(function(item){return item.id===id});if(!layer)return false;
    var current=layer.depth||0,value=target.valueAsNumber;
    var next=Number.isFinite(value)?Math.max(0,Math.min(4,Math.round(value*depthScale)/depthScale)):current;
    if(next!==current){
      if(!target.dataset.undoCaptured){pushUndo(d,true);target.dataset.undoCaptured='true'}
      layer.depth=next;
    }
    $$(depthInputs,target.closest('.layer-depth')).forEach(function(input){input.value=next});
    return !!target.dataset.undoCaptured;
  }
  function finishLayerChange(d){redraw();sync();commit(d)}
  function changeLayer(action,id){
    var d=E.doc;if(!d)return;
    var index=d.layers.findIndex(function(layer){return layer.id===id}),layer=index<0?null:d.layers[index];
    if(action==='select'&&layer){d.activeLayerId=id;saveLayers(d);CB.save();sync();return}
    if(action==='add'||action==='duplicate'){
      if(d.layers.length>=24){CB.toast('A texture can have up to 24 layers.');return}
      pushUndo(d);var source=action==='duplicate'?layer:null;
      var created=makeLayer(action==='duplicate'?source.name+' copy':'Layer '+(d.layers.length+1),source?clone(source.data):new ImageData(d.w,d.h));
      if(source){created.visible=source.visible;created.opacity=source.opacity;created.depth=source.depth||0;created.mirrorDepth=!!source.mirrorDepth;created.depthMap.set(source.depthMap);created.recessMap.set(source.recessMap)}else if(supportsLayerDepth(d))created.depth=1;
      d.layers.splice(Math.max(0,index)+1,0,created);d.activeLayerId=created.id;finishLayerChange(d);return;
    }
    if(action==='merge'){
      if(d.layers.length<2)return;
      if(d.layers.some(function(item){return item.depth>0||item.recessMap&&item.recessMap.some(function(value){return value>0})})){CB.toast('Remove raised or recessed pixel depths before merging, so the 3D shape is not flattened.');return}
      pushUndo(d);var merged=clone(composite(d));d.layers=[makeLayer('Merged',merged)];d.activeLayerId=d.layers[0].id;finishLayerChange(d);return;
    }
    if(!layer)return;
    if(action==='delete'){
      if(d.layers.length<=1){CB.toast('Keep at least one layer in the texture.');return}
      pushUndo(d);d.layers.splice(index,1);if(d.activeLayerId===id)d.activeLayerId=d.layers[Math.min(index,d.layers.length-1)].id;finishLayerChange(d);return;
    }
    if(action==='visibility'){pushUndo(d);layer.visible=!layer.visible;finishLayerChange(d);return}
    if(action==='up'||action==='down'){
      var target=index+(action==='up'?1:-1);if(target<0||target>=d.layers.length)return;
      pushUndo(d);d.layers.splice(index,1);d.layers.splice(target,0,layer);finishLayerChange(d);
    }
  }
  function sync(refreshLayers){
    textureColors();
    if(refreshLayers!==false)renderLayers();
    $('#brushCustom').value=E.size;
    toolButtons.forEach(function(b){b.setAttribute('aria-pressed',b.dataset.t===E.tool)});
    if(lastTool!==E.tool){var more=$('#morePaintTools');if(more)more.open=!!more.querySelector('[data-t="'+E.tool+'"]');lastTool=E.tool;}
    $$('.sg',$('#edSize')).forEach(function(b){b.setAttribute('aria-pressed',+b.dataset.v===E.size)});
    $('#edCat').value=E.cat.split('/')[0];
    $$('.tg[data-e]',ed).forEach(function(b){b.setAttribute('aria-checked',String(!!E[b.dataset.e]))});
    var d=E.doc;renderTextureGuide(d);$('#edRight').classList.toggle('off',!d||E.cur==='preview');$('#edUndo').disabled=!d||!d.undo.length;$('#edRedo').disabled=!d||!d.redo.length;
    var visible=!!d&&E.cur!=='preview';$('#canvasBar').hidden=!visible;$('#canvasFooter').hidden=!visible;$('#edTools').hidden=!visible;
    if(d){$('#canvasTextureName').textContent=d.e.n||d.id.split('/').pop();$('#canvasDocumentMeta').textContent=d.layout?(d.frameView?'Editing frame '+(d.frame+1)+' of '+d.layout.steps.length:'Full animation sheet'):'';}
    var help=E.hand?['Hand','Zoom in, then drag to move around. Click Hand again to paint.']:TOOL_HELP[E.tool];
    $('#canvasToolName').textContent=help[0];$('#canvasToolHint').textContent=help[1];var tg=$('#toolGuide');if(tg)tg.textContent=help[1];
    $('#canvasPan').setAttribute('aria-pressed',String(!!E.hand));area.classList.toggle('hand-mode',!!E.hand);
    $('#canvasGrid').setAttribute('aria-pressed',String(!!E.grid));
    $('#tintRow').hidden=!d||!MT.tintColor(d.e);$('#tintToggle').setAttribute('aria-checked',String(!!d&&d.viewTint));
    $('#edUndo').style.opacity=$('#edUndo').disabled?.4:1;$('#edRedo').style.opacity=$('#edRedo').disabled?.4:1;
    $('#edAlpha').value=E.alpha;
    animationControls.refresh();
  }
  ed.addEventListener('click',function(e){
    var t=e.target,b;
    if(t.closest('#edBack')){close();return}
    if(E.loading)return;
    if(b=t.closest('[data-texture-color]')){setColor(b.dataset.textureColor);setAlpha(Number(b.dataset.alpha)/255*100);return}
    if(t.closest('#texturePaletteMore')&&E.doc){E.doc.palettePage=((E.doc.palettePage||0)+1)%Math.ceil(E.doc.palette.length/PALETTE_PAGE);textureColors();return}
    if(t.closest('#tintToggle')&&E.doc){var d=E.doc;d.viewTint=!d.viewTint;E.p.tintView=E.p.tintView||{};E.p.tintView[d.id]=d.viewTint;CB.save();redraw();sync();renderLeft();renderTabs();ovl();return}
    if(t.closest('#textureImport,#canvasImport')){importImage();return}
    if(t.closest('#canvasSky')&&E.p&&E.p.type==='pack'){picker.close(false);window.BenchSky.open(E.p);return}
    if((b=t.closest('#pvSkyToggle'))&&E.cur==='preview'&&E.p?.sky){
      E.p.skyPreview=b.getAttribute('aria-pressed')!=='true';CB.save();syncPreviewSky();return;
    }
    if(t.closest('#layerAdd')){if(E.doc)changeLayer('add',E.doc.activeLayerId);return}
    if(t.closest('#layerDuplicate')){if(E.doc)changeLayer('duplicate',E.doc.activeLayerId);return}
    if(t.closest('#layerMerge')){changeLayer('merge');return}
    if(b=t.closest('[data-layer-select]')){changeLayer('select',b.dataset.layerSelect);return}
    if(b=t.closest('[data-layer-visibility]')){changeLayer('visibility',b.dataset.layerVisibility);return}
    if(b=t.closest('[data-layer-up]')){changeLayer('up',b.dataset.layerUp);return}
    if(b=t.closest('[data-layer-down]')){changeLayer('down',b.dataset.layerDown);return}
    if(b=t.closest('[data-layer-delete]')){changeLayer('delete',b.dataset.layerDelete);return}
    if(t.closest('#edResetTexture')){if(E.doc&&confirm('Reset this texture to the vanilla default?')&&confirm('Are you sure? This will replace your edits with the vanilla texture.'))transform('reset');return}
    if(t.closest('#textureExport')){exportPNG();return}
    if(t.closest('#edDetails')){picker.close(false);CB.openDetails(E.p);return}
    if(t.closest('#edExport')){picker.close(false);window.ResourcePacks.exportProject(E.p);return}
    if(b=t.closest('#edL')){ed.classList.toggle('l-open');ed.classList.remove('r-open','frames-open');animationControls.layoutRail();return}
    if(b=t.closest('#edR')){ed.classList.toggle('r-open');ed.classList.remove('l-open','frames-open');animationControls.layoutRail();return}
    if(t.closest('#edC')&&!t.closest('#canvasBar')&&(ed.classList.contains('l-open')||ed.classList.contains('r-open')||ed.classList.contains('frames-open'))){ed.classList.remove('l-open','r-open','frames-open');animationControls.layoutRail()}
    if(b=t.closest('#edTools .tb')){E.hand=false;E.tool=b.dataset.t;if(E.tool!=='select'&&E.doc&&E.doc.selection)E.doc.selection=null;sync();ovl();return}
    if(t.closest('#canvasPan')){E.hand=!E.hand;sync();ovl();return}
    if(t.closest('#canvasGrid')){E.grid=!E.grid;setZoom(E.zoom);sync();return}
    if(t.closest('#canvasZoomIn')){setZoom(E.zoom*1.25,false);return}
    if(t.closest('#canvasZoomOut')){setZoom(E.zoom/1.25,false);return}
    if(b=t.closest('#edSize .sg')){E.size=+b.dataset.v;sync();ovl();return}
    if(b=t.closest('#edFolders [data-folder]')){E.cat=b.dataset.folder;E.page=0;renderLeft();sync();persist();return}
    if(b=t.closest('#faceBar [data-face-texture]')){if(E.doc){E.faceModel=E.faceModel||MT.blockModel(E.doc.e,E.catalog);pickRes(b.dataset.faceTexture,true)}return}
    if(t.closest('#guidePreview')){activate('preview');return}
    if(t.closest('#edRetry')){activate(E.cur);return}
    if(b=t.closest('.tg[data-e]')){var k=b.dataset.e;E[k]=!E[k];if(k==='grid'||k==='uv'){setZoom(E.zoom)}sync();return}
    if(b=t.closest('.cw')){setColor(b.dataset.c);return}
    if(b=t.closest('[data-pg]')){if(b.disabled)return;E.page=+b.dataset.pg;renderLeft();return}
    if(b=t.closest('.tx[data-id]')){openTex(b.dataset.id);return}
    if(b=t.closest('[data-x]')){e.stopPropagation();closeTab(b.dataset.x);return}
    if(b=t.closest('#edTabs .tab')){activate(b.dataset.id);return}
    if(b=t.closest('[data-a]')){transform(b.dataset.a);return}
    if(t.closest('#edFit')){if(E.doc){E.doc.panX=E.doc.panY=0;setZoom(fitZoom(E.doc),true);area.scrollLeft=area.scrollTop=0;}return}
    if(t.closest('#edUndo')){undo();return}
    if(t.closest('#edRedo')){redo();return}
  });
  ed.addEventListener('input',function(e){
    var target=e.target,d=E.doc;if(!d)return;
    if(target.matches('[data-layer-depth]')){updateLayerDepth(d,target);return}
    if(!target.matches('[data-layer-opacity]'))return;
    var layer=d.layers.find(function(item){return item.id===target.dataset.layerOpacity});if(!layer)return;
    if(!target.dataset.undoCaptured){pushUndo(d,true);target.dataset.undoCaptured='true'}
    layer.opacity=Math.max(0,Math.min(1,Number(target.value)/100));
    target.parentNode.querySelector('output').value=target.value+'%';
    redraw();
  });
  ed.addEventListener('change',function(e){
    var target=e.target,d=E.doc;if(!d)return;
    if(target.matches('[data-layer-name]')){
      var layer=d.layers.find(function(item){return item.id===target.dataset.layerName}),name=target.value.trim().slice(0,40);
      if(layer&&name&&layer.name!==name){pushUndo(d,true);layer.name=name;commit(d)}
      else if(layer)target.value=layer.name;
    }else if(target.matches(depthInputs)){
      if(updateLayerDepth(d,target)){delete target.dataset.undoCaptured;commit(d,false)}
    }else if(target.matches('[data-layer-opacity]')){
      delete target.dataset.undoCaptured;commit(d);
    }else if(target.matches('[data-layer-mirror]')){
      var mirrorLayer=d.layers.find(function(item){return item.id===target.dataset.layerMirror});if(!mirrorLayer)return;
      pushUndo(d,true);mirrorLayer.mirrorDepth=!!target.checked;redraw();commit(d);
    }
  });
  $('#textureLayers').addEventListener('keydown',function(e){
    if(e.key==='Enter'&&e.target.matches('[data-layer-depth-value]')){e.preventDefault();e.target.blur()}
  });
  $('#edCat').innerHTML=MT.options();
  $('#edCat').addEventListener('change',function(){E.cat=this.value;E.page=0;renderLeft();persist()});
  $('#edZoom').addEventListener('input',function(){setZoom(+this.value,false)});
  $('#brushCustom').addEventListener('input',function(){E.size=Math.max(1,Math.min(32,Math.round(Number(this.value)||1)));ovl();});
  $('#brushCustom').addEventListener('change',sync);
  $('#texturePicker').addEventListener('change',function(){if(this.files[0])importImage(this.files[0]);this.value='';});
  $('#edAlpha').addEventListener('input',function(){setAlpha(+this.value)});
  $('#edHex').addEventListener('input',function(){var v=this.value.trim();if(v[0]!=='#')v='#'+v;if(/^#[0-9a-f]{6}$/i.test(v))setColor(v)});
  window.addEventListener('resize',function(){if(ed.classList.contains('show'))renderLeft()});
  function releaseSpaceHand(){if(spaceHand===null)return;endPan();E.hand=spaceHand;spaceHand=null;sync();ovl();}
  document.addEventListener('keyup',function(e){if(e.code==='Space'||e.key===' ')releaseSpaceHand()});
  window.addEventListener('blur',releaseSpaceHand);
  document.addEventListener('paste',function(e){
    if(e.defaultPrevented||!ed.classList.contains('show')||document.querySelector('dialog[open]')||!picker.panel.hidden||e.target.closest('input,textarea,select,[contenteditable]:not([contenteditable="false"])'))return;
    var files=e.clipboardData&&Array.from(e.clipboardData.files);if(files&&files.length===1){e.preventDefault();importImage(files[0]);}
  });
  var shiftedCanvasControls={n:'layerAdd',x:'mirrorHorizontal',y:'mirrorVertical'};
  document.addEventListener('keydown',function(e){
    if(!ed.classList.contains('show'))return;
    if(e.defaultPrevented||e.isComposing||document.querySelector('dialog[open]')||!picker.panel.hidden||E.loading)return;
    var t=e.target,typing=t&&t.closest('input,textarea,select,[contenteditable]:not([contenteditable="false"])');
    var mod=e.ctrlKey||e.metaKey,k=e.key.toLowerCase();
    if(typing)return;
    if(mod&&k==='s'){e.preventDefault();CB.save();window.LocalStore.flush();return}
    if(mod&&k==='z'){e.preventDefault();if(e.shiftKey)redo();else undo();return}
    if(mod&&k==='y'){e.preventDefault();redo();return}
    if(mod&&!e.altKey&&k==='f'){e.preventDefault();$('#edQ').focus();$('#edQ').select();return}
    if(mod&&e.shiftKey&&!e.altKey&&k==='i'){e.preventDefault();if(!e.repeat)importImage();return}
    if(mod&&k==='e'&&(e.shiftKey||e.altKey)){e.preventDefault();if(!e.repeat){if(e.altKey)exportPNG();else window.ResourcePacks.exportProject(E.p)}return}
    if(mod&&E.doc&&E.doc.layout&&!e.altKey&&(k==='d'||e.shiftKey&&(k==='c'||k==='x'||k==='v'))){
      e.preventDefault();if(!e.repeat)frameAction({d:'duplicate',c:'copy',x:'cut',v:'paste'}[k]);return;
    }
    if(mod&&e.shiftKey&&k==='a'){e.preventDefault();selectionAction('none');return}
    var actions={a:'all',c:'copy',x:'cut',v:'paste'};
    if(mod&&!e.altKey&&actions[k]){e.preventDefault();selectionAction(actions[k]);return}
    if(mod)return;
    if(e.altKey){
      if(k==='arrowleft'||k==='arrowright'){e.preventDefault();var tabs=E.open.concat('preview'),index=tabs.indexOf(E.cur);activate(tabs[(index+(k==='arrowright'?1:-1)+tabs.length)%tabs.length]);}
      return;
    }
    if(k==='escape'){if(E.doc&&E.doc.selection)selectionAction('none');else if(ed.classList.contains('l-open')||ed.classList.contains('r-open')||ed.classList.contains('frames-open')){ed.classList.remove('l-open','r-open','frames-open');animationControls.layoutRail()}else close();e.preventDefault();return}
    if(k==='delete'||k==='backspace'){e.preventDefault();if(E.doc&&E.doc.selection)selectionAction('clear');return}
    if(k==='?'){e.preventDefault();window.AppShell.help();return}
    if(k==='p'){e.preventDefault();if(!e.repeat){releaseSpaceHand();activate(E.cur==='preview'?(E.last||E.open[0]):'preview')}return}
    if(k==='w'&&e.shiftKey){e.preventDefault();if(!e.repeat)closeTab(E.cur);return}
    if(k===','||k==='.'){
      var pager=$('#edPager'),pageButton=$('[aria-keyshortcuts="'+k+'"]',pager);
      if(pager.hidden||!pageButton||pageButton.disabled)return;
      e.preventDefault();
      if(!e.repeat){
        var toggle=$('#edL');
        if(toggle.getClientRects().length&&!ed.classList.contains('l-open'))toggle.click();
        pageButton.click();
      }
      return;
    }
    if(E.cur==='preview'){
      if(k==='f'||k==='0'){e.preventDefault();preview.reset();return}
      if(k==='+'||k==='='||k==='-'){e.preventDefault();preview.zoom=Math.max(.35,Math.min(3,preview.zoom*(k==='-'?1/1.15:1.15)));preview.transform();return}
      if(k.startsWith('arrow')){e.preventDefault();var step=e.shiftKey?15:5;if(k==='arrowleft')preview.ry-=step;if(k==='arrowright')preview.ry+=step;if(k==='arrowup')preview.rx=Math.min(89,preview.rx+step);if(k==='arrowdown')preview.rx=Math.max(-89,preview.rx-step);preview.transform();return}
      if(k===' '&&!t.closest('button')){e.preventDefault();if(!e.repeat){preview.auto=!preview.auto;preview.syncAuto()}return}
      return;
    }
    if(!E.doc)return;
    var control=e.shiftKey&&shiftedCanvasControls[k];
    if(control){
      e.preventDefault();
      var button=document.getElementById(control);
      if(!e.repeat&&!button.disabled){if(drag)end();button.click();}
      return;
    }
    if(k===' '&&e.shiftKey&&E.doc.layout){e.preventDefault();if(!e.repeat){animationControls.setRailOpen(true);animationControls.playing?animationControls.stop():animationControls.play()}return}
    if(k===' '&&!t.closest('button')){e.preventDefault();if(spaceHand===null){if(drag)end();spaceHand=E.hand;E.hand=true;sync();ovl()}return}
    if(k==='f'&&e.shiftKey){e.preventDefault();if(!e.repeat&&!$('#edFramesToggle').hidden)$('#edFramesToggle').click();return}
    if(k==='a'&&e.shiftKey){e.preventDefault();if(!e.repeat){if(E.doc.layout)frameAction('duplicate');else if(!$('#canvasAnimate').hidden)$('#canvasAnimate').click()}return}
    if((k==='pageup'||k==='pagedown')&&E.doc.layout){e.preventDefault();selectAnimation(E.doc.frame+(k==='pageup'?-1:1),true);return}
    if(k==='g'&&e.shiftKey){e.preventDefault();if(!e.repeat)$('#canvasGrid').click();return}
    if(k==='h'){e.preventDefault();if(!e.repeat)$('#canvasPan').click();return}
    if(k==='f'){e.preventDefault();$('#edFit').click();return}
    if(k==='0'){e.preventDefault();setZoom(1,false);return}
    if(k==='c'){e.preventDefault();picker.open();return}
    var tool=toolKeys.get(k);
    if(tool){e.preventDefault();if(!e.repeat){releaseSpaceHand();E.hand=false;E.tool=tool;sync();ovl()}}
    else if(k==='['){e.preventDefault();E.size=Math.max(1,E.size-1);sync();ovl()}
    else if(k===']'){e.preventDefault();E.size=Math.min(32,E.size+1);sync();ovl()}
    else if(k==='='||k==='+'){e.preventDefault();setZoom(E.zoom*1.15,false)}
    else if(k==='-'){e.preventDefault();setZoom(E.zoom/1.15,false)}
  });

  [
    ['edUndo','Control+Z Meta+Z','Undo · Ctrl / ⌘ Z'],
    ['edRedo','Control+Shift+Z Meta+Shift+Z Control+Y','Redo · Ctrl / ⌘ Shift Z'],
    ['edExport','Control+Shift+E Meta+Shift+E','Export project · Ctrl / ⌘ Shift E'],
    ['textureExport','Control+Alt+E Meta+Alt+E','Export texture PNG · Ctrl / ⌘ Alt E'],
    ['edQ','Control+F Meta+F','Search textures · Ctrl / ⌘ F'],
    ['edCol','C','Choose color · C'],['edFit','F','Fit canvas · F'],
    ['canvasPan','H','Hand tool · H; hold Space to pan temporarily'],
    ['canvasGrid','Shift+G','Pixel grid · Shift G'],
    ['layerAdd','Shift+N','Add a transparent layer · Shift N'],
    ['mirrorHorizontal','Shift+X','Mirror left–right · Shift X'],
    ['mirrorVertical','Shift+Y','Mirror top–bottom · Shift Y'],
    ['canvasZoomIn','+ =','Zoom in · +'],['canvasZoomOut','-','Zoom out · −'],
    ['edFramesToggle','Shift+F','Show or hide frames · Shift F'],
    ['canvasAnimate','Shift+A','Create animation · Shift A'],
    ['animPlay','Space','Play / pause · Space in the frame panel; Shift Space on canvas'],
    ['animEarlier','Alt+ArrowUp','Move frame earlier · Alt ↑ in the frame panel'],
    ['animLater','Alt+ArrowDown','Move frame later · Alt ↓ in the frame panel'],
    ['pvReset','F 0','Reset 3D view · F / 0'],['pvAuto','Space','Toggle auto-rotation · Space in 3D'],
    ['canvasHelp','F1 Shift+Slash','Help and keyboard shortcuts · F1 / ?']
  ].forEach(function(item){var element=document.getElementById(item[0]);element.setAttribute('aria-keyshortcuts',item[1]);element.title=item[2];});
  $('#canvasImport').setAttribute('aria-keyshortcuts','Control+Shift+I Meta+Shift+I');

  /* ---------- open / close ---------- */
  async function readPNG(file){
    if(!file||file.size>16777216)throw new Error('Choose a PNG smaller than 16 MB.');
    var header=new Uint8Array(await file.slice(0,24).arrayBuffer());
    if(header.length<24||![137,80,78,71,13,10,26,10].every(function(value,index){return value===header[index]}))throw new Error('Choose a valid PNG image.');
    var size=new DataView(header.buffer),w=size.getUint32(16),h=size.getUint32(20);
    if(!w||!h||w*h>16777216)throw new Error('Choose a PNG with at most 16 million pixels.');
    var url=URL.createObjectURL(file),image=new Image();image.src=url;
    try{await image.decode();var canvas=document.createElement('canvas');canvas.width=image.width;canvas.height=image.height;var context=canvas.getContext('2d');context.drawImage(image,0,0);return context.getImageData(0,0,canvas.width,canvas.height)}
    finally{URL.revokeObjectURL(url)}
  }
  async function importImage(file){
    var d=E.doc,token=activeToken;if(!d||E.cur==='preview'||E.loading){CB.toast('Open a texture on the canvas first, then import your image.');return;}
    if(drag)end();picker.close(false);releaseSpaceHand();endPan();
    var version=d.version,project=E.p,frame=d.layout?TA.frameRect(d.layout,d.frame):null;
    try{
      var shared=d.layout?d.layout.steps.filter(function(step){return step.index===d.layout.steps[Math.min(d.frame,d.layout.steps.length-1)].index;}).length:1;
      var sizeLock='';
      if(d.layers.length>1)sizeLock='All layers share the current texture size.';
      else if(d.layers.some(function(layer){return layer.depth||layer.depthMap.some(Boolean)||layer.recessMap.some(Boolean);}))sizeLock='Keep the current size to preserve the 3D depth.';
      var result=await ImageImporter.open({name:d.e.n||d.id,path:d.e.src,w:d.w,h:d.h,skin:E.p.type==='skin',animated:!!d.layout,frame:frame,frameNumber:d.frame,shared:shared,tintColor:MT.tintColor(d.e),viewTint:d.viewTint,sizeLock:sizeLock},file);
      if(!result)return;
      if(token!==activeToken||E.doc!==d||E.p!==project||d.version!==version){CB.toast('The open texture changed. Import the image again into the current texture.');return;}
      var image=result.data;
      if(E.p.type==='skin'&&(image.width!==64||image.height!==64))throw new Error('Skins need a 64×64 Minecraft layout.');
      if(d.layout){
        var r=result.scope==='frame'?frame:{x:0,y:0,w:d.w,h:d.h};
        if(image.width!==r.w||image.height!==r.h)throw new Error('Keep the current dimensions to preserve this animation.');
        var next=clone(activeLayer(d).data);for(var y=0;y<r.h;y++)next.data.set(image.data.subarray(y*r.w*4,(y+1)*r.w*4),((r.y+y)*d.w+r.x)*4);image=next;
      }
      if(sizeLock&&(image.width!==d.w||image.height!==d.h))throw new Error(sizeLock);
      pushUndo(d);activeLayer(d).data=image;activeLayer(d).dirty=true;d.selection=null;redraw();setZoom(fitZoom(d),true);ovl();
      var saved=await commit(d);
      if(saved)CB.toast(result.scope==='frame'?'Image applied to frame '+(d.frame+1)+'. Undo restores its pixels.':'Texture replaced. Image applied and saved locally. Undo restores the previous pixels.');
      else CB.toast('Image applied, but it could not be saved locally. Export a backup or retry saving.');
    }catch(error){CB.toast(error.message)}
  }
  async function exportPNG(){
    if(!E.doc)return;if(drag)end();var d=E.doc;
    try{var blob=await codec.png(clone(d.data));BenchArchive.download(blob,d.id.split('/').pop().replace(':','-')+'.png');CB.toast('Texture PNG downloaded.')}catch(error){CB.toast(error.message)}
  }
  function refreshDetails(){
    if(!E.p)return;
    $('#edName').textContent=E.p.name;$('#edDetails').hidden=$('#canvasSky').hidden=E.p.type==='skin';var pl=$('#edPackLabel');if(pl)pl.textContent=E.p.type==='skin'?'Skin':'Texture pack';
    var ln=$('.local-note',ed);if(ln)ln.textContent=E.p.type==='skin'?'Autosaves on this device · export a PNG':'Autosaves on this device · export a ZIP to share';
    $('#edExport').setAttribute('aria-label',E.p.type==='skin'?'Export skin PNG':'Export Minecraft resource pack ZIP');$('#edExport').title=E.p.type==='skin'?'Export skin PNG':'Export resource pack ZIP';renderPal();
  }
  async function open(p){
    await CB.ready;
    endPan();E.hand=false;
    lastTool=null;$$('#edRight details').forEach(function(details){details.open=false});
    if(drag)end();
    var token=++activeToken;preview.stop();preview.setSky(null);picker.close(false);ImageImporter.close();animationControls.stop();
    if(packSession){packSession.release();packSession=null;}
    E.loading=true;E.doc=null;E.catalog=MT;$('#edQ').disabled=true;
    E.p=p;p.edits=p.edits||{};E.docs={};E.pending={};BC={};E.faceModel=null;E.open=[];E.cur=null;E.last=null;E.q='';E.page=0;E.tool='pencil';E.size=1;E.mx=E.my=false;E.alpha=100;E.grid=D.set.grid!==false;hover=null;animationControls.refresh();
    textureTabs.replaceChildren();textureTabs.scrollLeft=0;previewTab.setAttribute('aria-selected','false');
    $('#edName').textContent=p.name;$('#edPath').textContent='';$('#edArea').style.display='none';$('#edPv').classList.remove('on');$('#edRight').classList.add('off');
    $('#rowUV').hidden=p.type!=='skin';
    $('#edEmpty').style.display='flex';$('#edEmpty b').textContent='Opening local project…';$('#edEmpty span').textContent='';
    ed.classList.remove('l-open','r-open','frames-open');ed.classList.add('show');document.body.style.overflow='hidden';Motion.editor(ed);
    if(window.EditorLayout)window.EditorLayout.fit();
    $('#app>.main').inert=true;$('#app>.sb').inert=true;
    try{
      var session=await window.ResourcePacks.openCatalog(p);
      if(token!==activeToken){session.release();return;}
      packSession=session;E.catalog=session.catalog;
    }catch(error){
      if(token===activeToken){E.loading=false;$('#edEmpty b').textContent='Could not open project';$('#edEmpty span').textContent=error.message;}
      throw error;
    }
    E.loading=false;$('#edQ').disabled=false;$('#edCat').innerHTML=E.catalog.options();
    var migrated={};Object.keys(p.edits).forEach(function(id){var e=entry(id);migrated[e?e.id:id]=p.edits[id]});p.edits=migrated;
    $('#edQ').value='';renderRes();
    E.open=(p.open||[]).map(function(id){var e=entry(id);return e&&e.id}).filter(Boolean);
    E.open=Array.from(new Set(E.open));
    var initial=entry(p.type==='skin'?'skin':p.texture||p.block||'block/grass_block_top'),first=initial?initial.id:ents()[0].id;
    var selected=p.cur&&entry(p.cur),cur=p.cur==='preview'?'preview':selected?selected.id:null;
    if(!E.open.length){E.open=[first];cur=first}
    if(cur===null||(cur!=='preview'&&E.open.indexOf(cur)<0))cur=E.open[0];
    var last=entry(p.last);E.last=cur==='preview'?(last&&E.open.includes(last.id)?last.id:E.open[0]):cur;
    E.cat=p.type==='skin'?'':(E.catalog.folders[p.folder]?p.folder:entry(E.last).folder);
    E.page=pageForTexture(E.last);
    preview.reset();setColor((D.set.recent||[])[0]||'#7ac24a');setAlpha(100);refreshDetails();return activate(cur);
  }
  function close(){
    releaseSpaceHand();endPan();E.hand=false;
    if(drag)end();activeToken++;preview.stop();preview.setSky(null);picker.close(false);ImageImporter.close();animationControls.stop();
    if(E.p&&!E.loading)persist();
    ed.classList.remove('show','l-open','r-open','frames-open');document.body.style.overflow='';
    $('#app>.main').inert=false;$('#app>.sb').inert=false;
    if(packSession){packSession.release();packSession=null;}
    E.doc=null;E.p=null;E.loading=false;E.docs={};E.pending={};BC={};E.catalog=MT;drag=null;CB.save();CB.renderAll();
  }
  window.Ed={open:open,close:close,refreshDetails:refreshDetails,readPNG:readPNG,importImage:importImage,replacePNG:importImage,exportPNG:exportPNG,selectionAction:selectionAction,toolShortcuts:toolShortcuts,refreshLayout:function(light){if(E.p&&!E.loading&&ed.classList.contains('show')){if(!light)renderLeft();if(E.cur==='preview')preview.transform();else fitViewport()}},prepareExport:function(){if(drag)end();CB.save()}};
})();
