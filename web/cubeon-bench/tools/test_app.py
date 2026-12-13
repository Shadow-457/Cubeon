#!/usr/bin/env python3
"""Browser workflows for editing, portable backups, Trash, and offline reloads."""
import argparse
import importlib.util
import json
from pathlib import Path
import threading
from http.server import ThreadingHTTPServer

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('bench_serve', ROOT / 'tools/serve.py')
serve = importlib.util.module_from_spec(spec)
spec.loader.exec_module(serve)


class Handler(serve.Handler):
    def log_message(self, *_):
        pass


def pixel(page, x=0, y=0):
    return page.locator('#ec').evaluate('(cv,p)=>Array.from(cv.getContext("2d").getImageData(p[0],p[1],1,1).data)', [x, y])


def preview_pixel(page, x=0, y=0, face=None):
    return page.evaluate('''async p=>{
      const face=document.querySelector(p.face?'.pv-face-'+p.face:'.pv-face[data-texture]');
      const match=face&&/url\\(["']?(.*?)["']?\\)/.exec(getComputedStyle(face).backgroundImage);
      if(!match)throw new Error('3D preview texture is missing');
      const image=new Image();image.src=match[1];await image.decode();
      const canvas=document.createElement('canvas');canvas.width=image.width;canvas.height=image.height;
      const context=canvas.getContext('2d');context.drawImage(image,0,0);
      return Array.from(context.getImageData(p.x,p.y,1,1).data);
    }''', {'x': x, 'y': y, 'face': face})


def relief_preview_pixel(page, x=0, y=0, face='top'):
    return page.evaluate('''async p=>{
      const face=document.querySelector('.pv-face-'+p.face+'[data-relief-pixel]');
      const match=face&&/url\\(["']?(.*?)["']?\\)/.exec(getComputedStyle(face).backgroundImage);
      if(!match)throw new Error('3D relief texture is missing');
      const image=new Image();image.src=match[1];await image.decode();
      const canvas=document.createElement('canvas');canvas.width=image.width;canvas.height=image.height;
      const context=canvas.getContext('2d');context.drawImage(image,0,0);
      return Array.from(context.getImageData(p.x,p.y,1,1).data);
    }''', {'x': x, 'y': y, 'face': face})


def draw(page, start, end=None, shift=False):
    page.locator('#ec').evaluate('''(cv,o)=>{
      const r=cv.getBoundingClientRect(), point=p=>({button:0,pointerId:17,bubbles:true,shiftKey:o.shift,
        clientX:r.left+(p[0]+.5)*r.width/cv.width,clientY:r.top+(p[1]+.5)*r.height/cv.height});
      cv.dispatchEvent(new PointerEvent('pointerdown',point(o.start)));
      if(o.end)cv.dispatchEvent(new PointerEvent('pointermove',point(o.end)));
      cv.dispatchEvent(new PointerEvent('pointerup',point(o.end||o.start)));
    }''', {'start': start, 'end': end, 'shift': shift})


def texture(page, identifier):
    page.locator('#edQ').fill(identifier)
    page.locator('#edRes button[data-id="' + identifier + '"]').click()
    page.wait_for_function('id=>document.querySelector("#edPath").textContent===id&&document.querySelector("#edArea").style.display!=="none"', arg='textures/' + identifier + '.png')


def seed_saved_map(page, project_id, texture_id, map_name, index, value=1, layer_index=0):
    page.evaluate('''async args=>{
      const project=CB.find(args.project),id=args.textureId;
      Ed.close();
      project.textureLayers=project.textureLayers||{};
      let stack=project.textureLayers[id];
      if(!stack){
        const entry=MinecraftTextures.resolve(id),image=await MinecraftTextures.load(entry);
        const canvas=document.createElement('canvas');canvas.width=canvas.height=16;
        const context=canvas.getContext('2d');context.drawImage(image,0,0,16,16);
        const pixels=TextureCodec.encode(context.getImageData(0,0,16,16));
        project.edits=project.edits||{};project.edits[id]=pixels;
        stack={activeLayerId:'base',layers:[{id:'base',name:'Base',visible:true,opacity:1,depth:0,
          depthMap:new Array(256).fill(0),recessMap:new Array(256).fill(0),pixels:pixels}]};
        project.textureLayers[id]=stack;
      }
      const layer=stack.layers[args.layerIndex];
      if(!layer)throw new Error('Saved texture layer not found.');
      if(args.mapName==='depthMap'){
        // Simulate the pre-brush uniform raised layer and its quarter-pixel cut.
        delete layer.depthFrames;layer.depth=1;
      }
      layer[args.mapName]=layer[args.mapName]||new Array(256).fill(0);
      layer[args.mapName][args.index]=args.value;
      CB.save();
      await Ed.open(project);
    }''', {'project': project_id, 'textureId': texture_id, 'mapName': map_name,
          'index': index, 'value': value, 'layerIndex': layer_index})
    page.wait_for_function('id=>document.querySelector("#edPath").textContent==="textures/"+id+".png"&&document.querySelector("#edArea").style.display!=="none"', arg=texture_id)


def choose_color(page, value):
    if page.locator('[data-t="depth"]').get_attribute("aria-pressed") == "true":
        choose_tool(page, "pencil")
    if page.locator('#editTab').get_attribute('aria-selected') != 'true':
        page.locator('#editTab').click()
    page.locator('#edCol').click()
    page.locator('#colorHex').fill(value)
    page.locator('#colorClose').click()


def choose_tool(page, name):
    button = page.locator('[data-t="' + name + '"]')
    if not button.is_visible():
        page.locator('#morePaintTools summary').click()
    button.click()


def paint_depth(page, point, amount=1, mode='raise', end=None):
    before = pixel(page, *point)
    choose_tool(page, 'depth')
    page.locator(f'[data-depth-mode="{mode}"]').click()
    if mode != 'erase':
        page.locator('#depthBrushAmount').fill(str(amount))
        page.locator('#depthBrushAmount').press('Enter')
        assert float(page.locator('#depthBrushRange').input_value()) == amount
    draw(page, point, end)
    assert pixel(page, *point) == before


def run(browser, url, artifacts):
    context = browser.new_context(viewport={'width': 1440, 'height': 900}, color_scheme='light', accept_downloads=True)
    context.route('https://fonts.googleapis.com/**', lambda route: route.fulfill(status=200, content_type='text/css', body=''))
    page = context.new_page()
    cdp = context.new_cdp_session(page)
    # Exercise current preview assets instead of a stale waiting service-worker cache.
    cdp.send('Network.setBypassServiceWorker', {'bypass': True})
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(url, wait_until='domcontentloaded', timeout=15000)
    page.wait_for_function('window.CB && window.Ed && window.Workspace')
    assert page.locator('#guest').evaluate('e=>getComputedStyle(e).borderRadius') == '0px'
    page.evaluate('async()=>{await CB.ready;CB.D.set.calm=true;await enterApp({name:"Builder"})}')
    page.locator('#app.on').wait_for()
    page.wait_for_function('navigator.serviceWorker.controller && document.querySelector("#connectionBadge").dataset.ready==="true"', timeout=30000)
    page.screenshot(path=str(artifacts / 'before-home.png'))
    assert page.get_by_role('heading', name='Your workshop').is_visible()
    assert page.locator('#home-grid .first-project').count()==1
    assert page.locator('#home-grid .pc.add').count()==0
    assert page.locator('#home-lib').count()==0
    home_radii = page.evaluate('''()=>{
      const radius=selector=>getComputedStyle(document.querySelector(selector)).borderRadius;
      return [radius('.home-empty'),radius('#v-home .first-project'),radius('#streak'),radius('#app .nvb'),radius('#app .usr'),radius('#app .usr .av')];
    }''')
    assert home_radii == ['0px'] * 6, home_radii
    sidebar_spacing = page.evaluate('''()=>{
      const style=selector=>getComputedStyle(document.querySelector(selector));
      return [style('.sb').paddingTop,style('.sb').rowGap,style('.sbb').paddingLeft];
    }''')
    assert sidebar_spacing == ['24px','24px','8px'], sidebar_spacing
    home_padding = page.evaluate('''()=>{
      const padding=selector=>{
        const style=getComputedStyle(document.querySelector(selector));
        return [style.paddingTop,style.paddingRight,style.paddingBottom,style.paddingLeft];
      };
      return [padding('.home-empty'),padding('#streak')];
    }''')
    assert home_padding == [['24px','24px','24px','24px']] * 2, home_padding
    page.set_viewport_size({'width': 390, 'height': 844})
    mobile_sidebar_radii = page.evaluate('''()=>{
      const radius=selector=>getComputedStyle(document.querySelector(selector)).borderRadius;
      return [radius('#app .nvb'),radius('#app .usr'),radius('#app .usr .av')];
    }''')
    assert mobile_sidebar_radii == ['0px','0px','0px'], mobile_sidebar_radii
    mobile_home_padding = page.evaluate('''()=>{
      const style=getComputedStyle(document.querySelector('#v-home .card'));
      return [style.paddingTop,style.paddingRight,style.paddingBottom,style.paddingLeft];
    }''')
    assert mobile_home_padding == ['20px','20px','20px','20px'], mobile_home_padding
    assert page.locator('#app [data-new]:visible').count() == 1
    assert page.evaluate('document.documentElement.scrollWidth === innerWidth')
    nav_motion = page.locator('.nv').evaluate('''nav=>{
      CB.D.set.calm=false;
      CB.renderAll();
      const indicator=nav.querySelector('.nav-indicator');
      const buttons=[...nav.querySelectorAll('.nvb')];
      const widths=buttons.map(button=>button.getBoundingClientRect().width);
      const settings=nav.querySelector('[data-go="settings"]');
      settings.click();
      const result={
        transitions:indicator.getAnimations().map(animation=>animation.transitionProperty),
        stableButtons:buttons.every((button,index)=>button.getBoundingClientRect().width===widths[index]),
        accentMovesWithFill:getComputedStyle(indicator).boxShadow!=='none' &&
          getComputedStyle(settings).boxShadow==='none'
      };
      CB.D.set.calm=true;
      CB.go('home');
      return result;
    }''')
    assert nav_motion == {'transitions': ['transform'], 'stableButtons': True, 'accentMovesWithFill': True}, nav_motion
    page.set_viewport_size({'width': 1440, 'height': 900})
    light_background = page.locator('body').evaluate('e=>getComputedStyle(e).backgroundColor')
    page.locator('#tTop').click()
    page.evaluate('async()=>{await CB.save();await LocalStore.flush()}')
    page.reload(wait_until='domcontentloaded')
    page.locator('#app.on').wait_for()
    assert page.locator('html').get_attribute('data-theme') == 'dark'
    assert page.locator('body').evaluate('e=>getComputedStyle(e).backgroundColor') != light_background
    page.screenshot(path=str(artifacts / 'dark-home.png'))
    page.locator('#home-grid .first-project').click()
    assert page.evaluate('''()=>{
      const style=selector=>getComputedStyle(document.querySelector(selector));
      const drawer=document.querySelector('#modal').getBoundingClientRect();
      return drawer.left>0 && drawer.right===innerWidth && drawer.height===innerHeight &&
        style('#modal .drawer-content').padding === style('#streak').padding &&
          ['#modal','#mn','#mcreate','#mminecraft'].every(selector=>style(selector).borderRadius === '0px');
    }''')
    page.locator('#mn').fill('Workshop pack')
    page.locator('#mcreate').click()
    page.wait_for_function('document.querySelector("#edArea").style.display!=="none" && document.querySelector("#edName").textContent==="Workshop pack"')
    pack_id = page.evaluate('CB.D.projects[0].id')
    page.wait_for_function('document.querySelector("#ec").getBoundingClientRect().height <= document.querySelector("#edArea").clientHeight-64')
    page.screenshot(path=str(artifacts / 'before-editor.png'))
    for width in (320, 390, 950):
        page.set_viewport_size({'width': width, 'height': 844})
        assert page.evaluate('''()=>{
          const header=document.querySelector('.edt'),footer=document.querySelector('.canvas-footer');
          const dock=document.querySelector('#edTools').getBoundingClientRect();
          const area=document.querySelector('#edArea').getBoundingClientRect();
          const fit=document.querySelector('#edFit').getBoundingClientRect();
          return header.scrollWidth<=header.clientWidth && footer.scrollWidth<=footer.clientWidth &&
            dock.right<=area.left && fit.right<=footer.getBoundingClientRect().right;
        }'''), width
        if width == 390:
            page.screenshot(path=str(artifacts / 'dark-editor-mobile.png'))
    page.set_viewport_size({'width': 1440, 'height': 900})
    page.wait_for_function('document.querySelector("#ec").getBoundingClientRect().width >= 400')
    print('PASS: workspace theme survives reload, one Home create action, and editor controls fit narrow viewports', flush=True)
    assert not page.locator('#et').is_hidden()
    raw = pixel(page)
    assert page.locator('#ec').bounding_box()['width'] >= 400
    assert page.locator('#editTab').get_attribute('aria-selected') == 'true'
    assert page.locator('#animationTab').is_visible() and page.locator('#animCreate').is_hidden()
    assert page.locator('#edTools .tb:visible').count() == 10
    assert page.locator('#edTools [data-t="depthDown"]').count() == 0
    assert page.locator('#brushCustom').is_hidden()
    assert page.locator('#canvasPan').is_visible() and page.locator('#canvasGrid').is_visible()
    page.keyboard.press('l')
    assert page.locator('[data-t="line"]').is_visible() and page.locator('#canvasToolName').inner_text() == 'Line'
    page.keyboard.press('b')
    assert page.locator('#edTools [data-t="pencil"]').get_attribute('aria-pressed') == 'true'
    fit_zoom = page.locator('#canvasZoomValue').inner_text()
    page.locator('#canvasZoomOut').click()
    assert page.locator('#canvasZoomValue').inner_text() != fit_zoom and pixel(page) == raw
    page.locator('#edZoom').evaluate('e=>{e.value=48;e.dispatchEvent(new Event("input"))}')
    page.locator('#canvasPan').click()
    bounds = page.locator('#edArea').bounding_box()
    canvas_before_pan = page.locator('#edWrap').bounding_box()
    page.mouse.move(bounds['x']+bounds['width']/2, bounds['y']+bounds['height']/2)
    page.mouse.down()
    page.mouse.move(bounds['x']+bounds['width']/2, bounds['y']+bounds['height']/2-100, steps=10)
    page.mouse.up()
    canvas_after_pan = page.locator('#edWrap').bounding_box()
    assert canvas_after_pan['y'] < canvas_before_pan['y']-50
    assert pixel(page) == raw and not page.locator('#edArea').evaluate('e=>e.classList.contains("is-panning")')
    page.locator('#canvasPan').click()
    page.locator('#edFit').click()
    assert page.locator('#canvasZoomValue').inner_text() == fit_zoom
    page.locator('#canvasGrid').click()
    assert page.locator('#edWrap').evaluate('e=>e.classList.contains("nogrid")') and pixel(page) == raw
    page.locator('#canvasGrid').click()
    assert page.locator('#edRight summary').filter(has_text='Canvas settings').count() == 0
    assert page.locator('#rowUV').is_hidden()
    print('PASS: drawing toolbar, keyboard tool switching, zoom/Fit, grid/pan, and pixel-safe navigation', flush=True)
    page.locator('#canvasHelp').click()
    assert 'Create animation' in page.locator('#shortcutDrawer').inner_text()
    page.locator('#shortcutDrawer [data-close-drawer]').click()
    assert page.evaluate('document.activeElement===document.querySelector("#canvasHelp")')
    tinted = page.locator('#et').evaluate('cv=>Array.from(cv.getContext("2d").getImageData(0,0,1,1).data)')
    assert raw[0] == raw[1] == raw[2] and tinted[0] != tinted[2]
    page.locator('#tintToggle').click()
    assert page.locator('#et').is_hidden() and pixel(page) == raw
    page.locator('#tintToggle').click()
    assert not page.locator('#et').is_hidden() and pixel(page) == raw
    assert page.locator('#editedToday').inner_text() == '0 textures edited today'
    handle = page.locator('#resize-left').bounding_box()
    assert handle['width']==8,handle
    before_width = page.locator('#edLeft').evaluate('e=>e.getBoundingClientRect().width')
    page.mouse.move(handle['x']+4, handle['y']+100)
    page.mouse.down()
    page.mouse.move(handle['x']+68, handle['y']+100)
    page.mouse.up()
    assert page.locator('#edLeft').evaluate('e=>e.getBoundingClientRect().width') > before_width + 40
    left_width = page.locator('#edLeft').evaluate('e=>e.getBoundingClientRect().width')
    page.mouse.move(handle['x']+120, handle['y']+100)
    assert page.locator('#edLeft').evaluate('e=>e.getBoundingClientRect().width') == left_width
    assert not page.locator('#ed').evaluate('e=>e.classList.contains("resizing")')
    page.locator('#resize-right').focus()
    page.keyboard.press('ArrowLeft')
    assert page.evaluate('CB.D.set.editorRight') == 304
    handle = page.locator('#resize-right').bounding_box()
    assert handle['width'] == 8, handle
    page.mouse.move(handle['x']+4, handle['y']+100)
    page.mouse.down()
    page.mouse.move(handle['x']-60, handle['y']+100, steps=12)
    page.mouse.up()
    assert page.locator('#edRight').evaluate('e=>e.getBoundingClientRect().width') == 368
    assert page.locator('#edLeft').evaluate('e=>e.getBoundingClientRect().width') == left_width
    assert page.evaluate('CB.D.set.editorRight') == 368
    page.locator('#resize-left').focus()
    for _ in range(12):
        page.keyboard.press('ArrowRight')
    page.locator('#resize-right').focus()
    for _ in range(12):
        page.keyboard.press('ArrowLeft')
    assert page.evaluate('CB.D.set.editorLeft === 460 && CB.D.set.editorRight === 460')
    page.locator('#edBack').click()
    assert page.locator('#homeNew').is_visible() and page.locator('#homeAll').is_visible()
    assert page.locator('#home-grid .pc.add').count() == 0
    page.set_viewport_size({'width': 950, 'height': 900})
    page.evaluate('id=>Ed.open(CB.find(id))', pack_id)
    page.wait_for_function('document.querySelector("#edArea").style.display!=="none"')
    assert page.locator('#edC').evaluate('e=>e.getBoundingClientRect().width') >= 320
    assert page.locator('#edLeft').evaluate('e=>e.getBoundingClientRect().width') >= 180
    assert page.locator('#edRight').evaluate('e=>e.getBoundingClientRect().width') >= 248
    handle = page.locator('#resize-left').bounding_box()
    page.mouse.move(handle['x']+4, handle['y']+100)
    page.mouse.down()
    page.mouse.move(handle['x']+200, handle['y']+100, steps=12)
    page.mouse.up()
    assert page.locator('#edC').evaluate('e=>e.getBoundingClientRect().width') >= 320
    page.set_viewport_size({'width': 1440, 'height': 900})
    page.locator('#resize-left').dblclick()
    page.locator('#resize-right').dblclick()
    print('PASS: natural colors preserve pixels; independent 8px sidebar handles stop on release, persist widths, and protect the canvas at 950px', flush=True)
    texture(page, 'block/stone')
    original = pixel(page, 0, 0)
    original_outside = pixel(page, 8, 8)
    choose_tool(page, 'select')
    draw(page, [0, 0], [3, 3])
    assert page.locator('#eo').evaluate('cv=>cv.getContext("2d").getImageData(0,0,cv.width,cv.height).data.some(v=>v!==0)')
    choose_color(page, '#CC2277')
    choose_tool(page, 'fill')
    assert page.locator('#canvasToolName').inner_text() == 'Fill'
    assert 'connected pixels' in page.locator('#canvasToolHint').inner_text()
    draw(page, [0, 0])
    assert pixel(page) == [204, 34, 119, 255]
    assert pixel(page, 8, 8) == original_outside
    choose_tool(page, 'select')
    draw(page, [0, 0], [3, 3])
    page.keyboard.press('Control+c')
    page.keyboard.press('Delete')
    assert pixel(page) == [0, 0, 0, 0]
    page.locator('#edUndo').click()
    assert pixel(page) == [204, 34, 119, 255]
    page.keyboard.press('Delete')
    page.keyboard.press('Control+v')
    assert pixel(page) == [204, 34, 119, 255]
    page.keyboard.press('Escape')
    choose_tool(page, 'ellipse')
    choose_color(page, '#1278AB')
    draw(page, [4, 4], [10, 10], shift=True)
    assert pixel(page, 7, 7) == [18, 120, 171, 255]
    page.locator('#brushOptions summary').click()
    page.locator('#brushCustom').fill('8')
    choose_tool(page, 'pencil')
    draw(page, [8, 8])
    assert pixel(page, 5, 5) == [18, 120, 171, 255]
    assert original != pixel(page)
    assert page.locator('#editedToday').inner_text() == '1 texture edited today'
    assert page.locator('#texturePalette [data-texture-color="#cc2277"]').count() == 1
    page.locator('#texturePalette [data-texture-color="#cc2277"]').click()
    assert page.locator('#edHex').input_value() == '#CC2277'
    print('PASS: selection confines fill, copy/clear/paste, undo, filled ellipse, custom brush', flush=True)

    # Real native PNG download and replacement, including undoable dimensions.
    with page.expect_download() as download:
        page.locator('#edContext').click()
        page.locator('#textureExport').click()
    png_path = artifacts / 'edited-stone.png'
    download.value.save_as(png_path)
    page.locator('#texturePicker').set_input_files(str(png_path))
    page.locator('#importApply').click()
    page.wait_for_function('document.querySelector("#toast").textContent.includes("Texture replaced")')
    encoded = page.evaluate('CB.find(' + json.dumps(pack_id) + ').edits["block/stone"]')
    assert encoded['w'] == 16 and encoded['h'] == 16
    print('PASS: native texture PNG download and replacement', flush=True)

    base_pixel = pixel(page)
    page.locator('#layersTab').click()
    page.locator('#layerAdd').click()
    layer_name = page.locator('#textureLayers .layer-name').first
    layer_name.fill('Blue overlay')
    layer_name.press('Enter')
    choose_color(page, '#11AAEE')
    choose_tool(page, 'pencil')
    draw(page, [0, 0])
    paint_depth(page, [0, 0])
    composite_pixel = pixel(page)
    assert composite_pixel == [17, 170, 238, 255]
    page.locator('[data-layer-opacity]').first.evaluate('''el=>{
      el.value='50';
      el.dispatchEvent(new Event('input',{bubbles:true}));
      el.dispatchEvent(new Event('change',{bubbles:true}));
    }''')
    page.wait_for_timeout(100)
    composite_pixel = pixel(page)
    page.locator('#previewTab').click()
    page.wait_for_function('document.querySelector("#edPv .pv-face[data-texture]")')
    assert preview_pixel(page) == composite_pixel
    relief_pixel = relief_preview_pixel(page)
    assert relief_pixel == composite_pixel, (relief_pixel, composite_pixel)
    layer_panel = page.locator('#edLayers #layerPanel')
    layer_panel.locator('[data-layer-visibility]').first.click()
    page.wait_for_timeout(100)
    assert preview_pixel(page) == base_pixel
    layer_panel.locator('[data-layer-visibility]').first.click()
    page.wait_for_timeout(100)
    assert preview_pixel(page) == composite_pixel
    assert page.locator('.pv-face[data-relief-pixel]').count() >= 5
    top_relief_size = page.locator('.pv-face-top[data-relief-pixel]').first.evaluate(
        'e=>[parseFloat(getComputedStyle(e).width),parseFloat(getComputedStyle(e).height)]')
    assert min(top_relief_size) > 170 / 16, top_relief_size
    assert page.evaluate('(id)=>{const p=CB.find(id);return p.textureLayers["block/stone"].layers.length===2&&p.textureLayers["block/stone"].layers.some(l=>l.name==="Blue overlay")}', pack_id)
    relief_export = page.evaluate('''async id=>{
      const blob=await ResourcePacks.buildZip(CB.find(id)),files=fflate.unzipSync(new Uint8Array(await blob.arrayBuffer()));
      const model=JSON.parse(new TextDecoder().decode(files['assets/minecraft/models/block/stone.json']));
      return {elements:model.elements.length,textures:Object.keys(files).filter(path=>path.includes('/textures/block/cubeon_relief/'))};
    }''', pack_id)
    assert relief_export['elements'] > 1 and len(relief_export['textures']) == 1
    page.locator('[data-layer-delete]').first.click()
    page.locator('#edTabs button.tab[data-id="block/stone"]').click()
    assert pixel(page) == base_pixel
    print('PASS: editable texture layers composite into the canvas and live 3D preview', flush=True)

    texture(page, 'block/grass_block_top')
    page.locator('#layersTab').click()
    page.locator('#layerAdd').click()
    assert page.locator('[data-layer-depth]').count() == 0
    choose_color(page, '#F04488')
    page.locator('#edSize [data-v="1"]').click()
    choose_tool(page, 'pencil')
    draw(page, [1, 1])
    paint_depth(page, [1, 1])
    grass_pixel = pixel(page, 1, 1)
    assert grass_pixel == [240, 68, 136, 255], grass_pixel
    page.locator('#previewTab').click()
    page.wait_for_function('document.querySelector("#edPv .pv-face[data-texture]")')
    assert page.locator('.pv-face[data-relief-pixel]').count() >= 5
    expected_grass_preview = page.evaluate('''rgba=>Array.from(MinecraftTextures.tintImage(new ImageData(new Uint8ClampedArray(rgba),1,1),'#91bd59').data)''', grass_pixel)
    assert preview_pixel(page, 1, 1, 'top') == expected_grass_preview
    page.locator('#pvAuto').click()
    before_rotation = page.locator('#pvW').evaluate('e=>e.style.transform')
    page.wait_for_timeout(250)
    assert page.locator('#pvW').evaluate('e=>e.style.transform') != before_rotation
    page.locator('#pvAuto').click()
    paused_rotation = page.locator('#pvW').evaluate('e=>e.style.transform')
    page.wait_for_timeout(100)
    assert page.locator('#pvW').evaluate('e=>e.style.transform') == paused_rotation
    page.screenshot(path=str(artifacts / 'grass-block-relief-preview.png'))
    grass_export = page.evaluate('''async id=>{
      const blob=await ResourcePacks.buildZip(CB.find(id)),files=fflate.unzipSync(new Uint8Array(await blob.arrayBuffer()));
      const model=JSON.parse(new TextDecoder().decode(files['assets/minecraft/models/block/grass_block.json']));
      const raised=model.elements.find(element=>Object.values(element.faces).some(face=>face.texture&&face.texture.includes('cubeon_relief')));
      return {elements:model.elements.length,relief:Object.keys(files).filter(path=>path.includes('/textures/block/cubeon_relief/')),
        raised:raised&&{from:raised.from,to:raised.to,faces:Object.keys(raised.faces)}};
    }''', pack_id)
    assert grass_export['elements'] > 1 and len(grass_export['relief']) == 1
    assert grass_export['raised']['from'][1] == 16 and grass_export['raised']['to'][1] == 17
    assert {'up', 'north', 'south', 'west', 'east'} <= set(grass_export['raised']['faces'])
    print('PASS: grass-block layer pixels protrude in 3D and export as Minecraft block geometry', flush=True)

    side_face = page.locator('.pv-face-front[data-texture-id="block/grass_block_side"]').first
    assert side_face.count() == 1
    side_face.click(force=True)
    page.wait_for_function('document.querySelector("#edPath").textContent==="textures/block/grass_block_side.png"')
    page.locator('#layersTab').click()
    page.locator('#layerAdd').click()
    assert page.locator('[data-layer-depth]').count() == 0
    choose_color(page, '#F04488')
    page.locator('#edSize [data-v="1"]').click()
    choose_tool(page, 'pencil')
    draw(page, [1, 1])
    paint_depth(page, [1, 1])
    page.locator('#previewTab').click()
    page.wait_for_function('document.querySelector("#edPv .pv-face[data-texture]")')
    side_preview_faces = page.locator('.pv-face[data-relief-pixel]').evaluate_all(
        'faces=>Array.from(new Set(faces.map(face=>Array.from(face.classList).find(name=>name.startsWith("pv-face-")))))')
    assert {'pv-face-front', 'pv-face-back', 'pv-face-left', 'pv-face-right'} <= set(side_preview_faces)
    # The painted cap spans the whole face. Use a side wall to measure the relief's row.
    side_walls = page.locator('.pv-face-front[data-relief-pixel][data-texture-id="block/grass_block_side"]:empty')
    side_relief_center_y = side_walls.first.evaluate('e=>new DOMMatrix(getComputedStyle(e).transform).m42')
    page.screenshot(path=str(artifacts / 'grass-block-side-relief-preview.png'))
    assert abs(side_relief_center_y - (-85 + 1.5 * 170 / 16)) < .01, side_relief_center_y
    side_export = page.evaluate('''async id=>{
      const blob=await ResourcePacks.buildZip(CB.find(id)),files=fflate.unzipSync(new Uint8Array(await blob.arrayBuffer()));
      const model=JSON.parse(new TextDecoder().decode(files['assets/minecraft/models/block/grass_block.json']));
      const raised=model.elements.filter(element=>Object.values(element.faces).some(face=>face.texture&&face.texture.includes('cubeon_relief')));
      return {elements:raised.length, bounds:raised.map(element=>({from:element.from,to:element.to})),
        uv:raised.flatMap(element=>Object.values(element.faces).map(face=>face.uv))};
    }''', pack_id)
    assert side_export['elements'] >= 4
    bounds = side_export['bounds']
    assert any(element['from'][2] < 0 for element in bounds)
    assert any(element['to'][2] > 16 for element in bounds)
    assert any(element['from'][0] < 0 for element in bounds)
    assert any(element['to'][0] > 16 for element in bounds)
    assert any(uv[2] - uv[0] == 1 or uv[3] - uv[1] == 1 for uv in side_export['uv'])
    print('PASS: grass-block side layers raise on all matching block faces in preview and export', flush=True)

    texture(page, 'block/dirt')
    assert page.locator('#edTools [data-t="depthDown"]').count() == 0
    seed_saved_map(page, pack_id, 'block/dirt', 'recessMap', 5 * 16 + 5)
    assert page.evaluate('(id)=>CB.find(id).textureLayers["block/dirt"].layers.some(layer=>layer.recessMap&&layer.recessMap.some(value=>value>0))', pack_id)
    page.locator('#previewTab').click()
    page.wait_for_function('document.querySelector("#edPv .pv-face[data-relief-pixel]")')
    side_recess_faces = page.locator('.pv-face[data-relief-pixel]').evaluate_all(
        'faces=>Array.from(new Set(faces.map(face=>Array.from(face.classList).find(name=>name.startsWith("pv-face-")))))')
    assert {'pv-face-front', 'pv-face-back', 'pv-face-left', 'pv-face-right', 'pv-face-top', 'pv-face-bottom'} <= set(side_recess_faces)
    side_recess_export = page.evaluate('''async id=>{
      const blob=await ResourcePacks.buildZip(CB.find(id)),files=fflate.unzipSync(new Uint8Array(await blob.arrayBuffer()));
      const model=JSON.parse(new TextDecoder().decode(files['assets/minecraft/models/block/grass_block.json']));
      const floors=model.elements.flatMap(element=>Object.entries(element.faces||{})
        .filter(([,face])=>face.texture&&face.texture.includes('cubeon_relief_grass_block_side_0')).map(([direction])=>direction));
      return {elements:model.elements.length,floors};
    }''', pack_id)
    assert side_recess_export['elements'] > 1
    assert {'north', 'south', 'west', 'east'} <= set(side_recess_export['floors'])
    print('PASS: flat-pixel recesses on block side textures form preview walls and export on every matching side', flush=True)

    texture(page, 'block/cactus_side')
    page.locator('#layersTab').click()
    page.locator('#layerAdd').click()
    assert page.locator('[data-layer-depth]').count() == 0
    choose_color(page, '#F04488')
    choose_tool(page, 'pencil')
    draw(page, [1, 1])
    paint_depth(page, [1, 1])
    page.locator('#previewTab').click()
    page.wait_for_function('document.querySelector("#edPv .pv-face[data-relief-pixel]")')
    cactus_export = page.evaluate('''async id=>{
      const blob=await ResourcePacks.buildZip(CB.find(id)),files=fflate.unzipSync(new Uint8Array(await blob.arrayBuffer()));
      const model=JSON.parse(new TextDecoder().decode(files['assets/minecraft/models/block/cactus.json']));
      return {top:model.elements[0],north:model.elements[1],west:model.elements[2],raised:model.elements.slice(3).length};
    }''', pack_id)
    assert cactus_export['top']['from'] == [0, 0, 0] and cactus_export['top']['to'] == [16, 16, 16]
    assert cactus_export['north']['from'] == [0, 0, 1] and cactus_export['north']['to'] == [16, 16, 15]
    assert cactus_export['west']['from'] == [1, 0, 0] and cactus_export['west']['to'] == [15, 16, 16]
    assert cactus_export['raised'] > 0
    print('PASS: partial cuboid block faces expose depth and export on the actual block bounds', flush=True)

    texture(page, 'block/stone')
    seed_saved_map(page, pack_id, 'block/stone', 'recessMap', 0)
    assert page.evaluate('(id)=>CB.find(id).textureLayers["block/stone"].layers[0].recessMap[0]', pack_id) == 1
    page.locator('#previewTab').click()
    page.wait_for_function('document.querySelector("#edPv .pv-face[data-relief-pixel]")')
    recessed_stone = page.evaluate('''async id=>{
      const blob=await ResourcePacks.buildZip(CB.find(id)),files=fflate.unzipSync(new Uint8Array(await blob.arrayBuffer()));
      const model=JSON.parse(new TextDecoder().decode(files['assets/minecraft/models/block/stone.json']));
      const bitmap=await createImageBitmap(new Blob([files['assets/minecraft/textures/block/cubeon_recess/stone.png']]));
      const canvas=document.createElement('canvas');canvas.width=canvas.height=16;
      const ctx=canvas.getContext('2d');ctx.drawImage(bitmap,0,0);bitmap.close();
      return {base:model.textures.cubeon_recess_base_stone,cutAlpha:ctx.getImageData(0,0,1,1).data[3],
        cavity:model.elements.some(element=>element.faces.up&&element.from[1]===15.75&&element.to[1]===15.75)};
    }''', pack_id)
    assert recessed_stone['base'] == 'minecraft:block/cubeon_recess/stone'
    assert recessed_stone['cutAlpha'] == 0 and recessed_stone['cavity']
    print('PASS: flat block pixels can be recessed below the face in preview and resource-pack export', flush=True)

    texture(page, 'item/ender_pearl')
    assert page.locator('#edTools [data-t="depthDown"]').count() == 0
    page.locator('#layersTab').click()
    page.locator('#layerAdd').click()
    assert page.locator('[data-layer-depth]').count() == 0
    choose_color(page, '#F04488')
    choose_tool(page, 'pencil')
    draw(page, [1, 1])
    paint_depth(page, [1, 1])
    page.locator('#previewTab').click()
    page.wait_for_function('document.querySelector("#edPv .pv-face[data-relief-pixel]")')
    pearl_export = page.evaluate('''async id=>{
      const blob=await ResourcePacks.buildZip(CB.find(id)),files=fflate.unzipSync(new Uint8Array(await blob.arrayBuffer()));
      const model=JSON.parse(new TextDecoder().decode(files['assets/minecraft/models/item/ender_pearl.json']));
      const raised=model.elements.filter(element=>Object.values(element.faces).some(face=>face.texture&&face.texture.includes('cubeon_relief')));
      return {guiLight:model.gui_light,raised:raised.length,first:raised[0]};
    }''', pack_id)
    assert pearl_export['guiLight'] == 'front' and pearl_export['raised'] > 0
    assert pearl_export['first']['from'][2] == 8.5 and pearl_export['first']['to'][2] == 9.5
    assert {'south', 'west', 'east', 'up', 'down'} <= set(pearl_export['first']['faces'])
    page.locator('#edTabs button.tab[data-id="item/ender_pearl"]').click()
    page.locator('#layersTab').click()
    page.locator('[data-layer-select="base"]').click()
    seed_saved_map(page, pack_id, 'item/ender_pearl', 'depthMap', 17, layer_index=1)
    assert page.evaluate('(id)=>CB.find(id).textureLayers["item/ender_pearl"].layers[1].depthMap[17]', pack_id) == 1
    page.locator('#previewTab').click()
    preview_z = page.locator('#pvW .pv-face-front[data-relief-pixel]').first.evaluate('e=>new DOMMatrix(getComputedStyle(e).transform).m43')
    assert abs(preview_z - 13.28125) < 0.001
    assert page.locator('#pvW .pv-face-back[data-relief-pixel]').count() > 0
    pearl_carved = page.evaluate('''async id=>{
      const blob=await ResourcePacks.buildZip(CB.find(id)),files=fflate.unzipSync(new Uint8Array(await blob.arrayBuffer()));
      const model=JSON.parse(new TextDecoder().decode(files['assets/minecraft/models/item/ender_pearl.json']));
      const raised=model.elements.filter(element=>Object.values(element.faces).some(face=>face.texture&&face.texture.includes('cubeon_relief')));
      return raised[0].to;
    }''', pack_id)
    assert pearl_carved[2] == 9.25
    page.locator('#edTabs button.tab[data-id="item/ender_pearl"]').click()
    page.locator('#layersTab').click()
    page.locator('[data-layer-select="base"]').click()
    flat_coord = page.evaluate('''id=>{
      const project=CB.find(id),stack=project.textureLayers['item/ender_pearl'];
      const base=TextureCodec.decode(stack.layers[0].pixels,project),raised=TextureCodec.decode(stack.layers[1].pixels,project);
      for(let i=0;i<256;i++)if(base.data[i*4+3]&&raised.data[i*4+3]===0)return [i%16,Math.floor(i/16)];
      return null;
    }''', pack_id)
    assert flat_coord
    flat_index = flat_coord[1] * 16 + flat_coord[0]
    seed_saved_map(page, pack_id, 'item/ender_pearl', 'recessMap', flat_index, value=16)
    assert page.evaluate('(args)=>CB.find(args[0]).textureLayers["item/ender_pearl"].layers[0].recessMap[args[1]]', [pack_id, flat_index]) == 16
    page.locator('#previewTab').click()
    page.wait_for_function('document.querySelector("#edPv .pv-face[data-relief-pixel]")')
    recessed_pearl = page.evaluate('''async ([id,index])=>{
      const blob=await ResourcePacks.buildZip(CB.find(id)),files=fflate.unzipSync(new Uint8Array(await blob.arrayBuffer()));
      const model=JSON.parse(new TextDecoder().decode(files['assets/minecraft/models/item/ender_pearl.json']));
      const bitmap=await createImageBitmap(new Blob([files['assets/minecraft/textures/item/cubeon_recess/ender_pearl.png']]));
      const canvas=document.createElement('canvas');canvas.width=canvas.height=16;
      const ctx=canvas.getContext('2d');ctx.drawImage(bitmap,0,0);bitmap.close();
      return {layer0:model.textures.layer0,cutAlpha:ctx.getImageData(index%16,Math.floor(index/16),1,1).data[3],
        cavity:model.elements.some(element=>element.from[2]===4.25&&element.to[2]===4.5&&element.faces.south&&element.faces.north)};
    }''', [pack_id, flat_index])
    assert 'item/cubeon_recess/ender_pearl' in recessed_pearl['layer0']
    assert recessed_pearl['cutAlpha'] == 0 and recessed_pearl['cavity']
    pearl_edge_geometry = page.evaluate('''()=>{
      const faces=[...document.querySelectorAll('#pvW .pv-face[data-relief-pixel]')];
      const invalid=faces.filter(face=>![face.style.width,face.style.height].every(value=>Number.isFinite(parseFloat(value))&&parseFloat(value)>0));
      return {faces:faces.length,invalid:invalid.length};
    }''')
    assert pearl_edge_geometry['faces'] > 0 and pearl_edge_geometry['invalid'] == 0, pearl_edge_geometry
    page.locator('#edPv').screenshot(path=str(artifacts / 'pearl-recess-edges.png'))
    print('PASS: saved Ender Pearl pixel cuts and recesses persist with valid preview geometry and export', flush=True)

    page.set_viewport_size({'width': 1440, 'height': 440})
    sidebar = page.locator('#edLayers')
    scroll_metrics = sidebar.evaluate('e=>({overflow:getComputedStyle(e).overflowY,scrollHeight:e.scrollHeight,clientHeight:e.clientHeight})')
    assert scroll_metrics['overflow'] in {'auto', 'scroll'} and scroll_metrics['scrollHeight'] > scroll_metrics['clientHeight'], scroll_metrics
    sidebar.evaluate('e=>e.scrollTop=e.scrollHeight')
    assert sidebar.evaluate('e=>e.scrollTop') > 0
    page.set_viewport_size({'width': 1440, 'height': 900})

    # Skin file import is a complete project and stays byte-compatible on export.
    skin_bytes = page.evaluate('''async()=>{
      const cv=document.createElement('canvas');cv.width=cv.height=64;
      const ctx=cv.getContext('2d');ctx.fillStyle='#4488BB';ctx.fillRect(0,0,64,64);
      return Array.from(new Uint8Array(await (await new Promise(ok=>cv.toBlob(ok))).arrayBuffer()));
    }''')
    page.locator('#packImport').set_input_files({'name': 'studio-skin.png', 'mimeType': 'image/png', 'buffer': bytes(skin_bytes)})
    page.wait_for_function('document.querySelector("#edName").textContent==="studio-skin" && document.querySelector("#ec").width===64')
    assert pixel(page) == [68, 136, 187, 255]
    skin_guide = page.locator('#edRight').get_by_role('switch', name='Skin guide')
    assert skin_guide.get_attribute('aria-checked') == 'true'
    skin_guide.click()
    assert skin_guide.get_attribute('aria-checked') == 'false'
    skin_guide.click()
    assert skin_guide.get_attribute('aria-checked') == 'true'
    assert pixel(page) == [68, 136, 187, 255]
    with page.expect_download() as skin_download:
        page.locator('#edExport').click()
    skin_download.value.save_as(artifacts / 'studio-skin.png')
    print('PASS: skin PNG import, canvas guide toggle, and real download', flush=True)

    # Keep original pack binary files and shared asset IDs through backup/Trash.
    page.evaluate('''async()=>{
      const files={'pack.mcmeta':new TextEncoder().encode(JSON.stringify({pack:{pack_format:34,description:'Fixture'}})),
        'extras/data.bin':new Uint8Array([0,255,42,19])};
      await LocalStore.putFiles('fixtureasset',files);
      const p={id:'pfixtureasset',assetId:'fixtureasset',name:'Imported fixture',type:'pack',size:16,pal:'meadow',
        textures:[],packMeta:{pack:{pack_format:34,description:'Fixture'}},minecraftVersion:'imported',
        created:Date.now(),edited:Date.now(),edits:{}};CB.D.projects.push(p);await CB.save();
      Workspace.removeProject(p.id);await LocalStore.flush();
    }''')
    page.locator('#edBack').click()
    page.locator('[data-go="projects"]').first.click()
    page.locator('#pj-grid [data-id="' + pack_id + '"] .dots').click()
    page.locator('#pop [data-a="fav"]').click()
    page.locator('#ft [data-v="favorite"]').click()
    assert page.locator('#pj-grid .pc[data-id]').count() == 1
    page.locator('#ft [data-v="all"]').click()
    page.locator('#pj-grid [data-id="' + pack_id + '"] .dots').click()
    page.locator('#pop [data-a="del"]').click()
    assert page.evaluate('CB.find(' + json.dumps(pack_id) + ')===undefined')
    page.locator('[data-go="settings"]').first.click()
    page.locator('[data-settings="trash"]').click()
    assert '2 projects' in page.locator('#trashCount').inner_text()
    page.locator('[data-restore="' + pack_id + '"]').click()
    assert page.evaluate('!!CB.find(' + json.dumps(pack_id) + ')')
    print('PASS: project favorites, recoverable Trash, and restoration', flush=True)

    with page.expect_download() as backup_download:
        page.locator('[data-settings="backups"]').click()
        page.locator('#backupWorkspace').click()
    backup_path = artifacts / 'workspace.cubeon.zip'
    backup_download.value.save_as(backup_path)
    import zipfile
    with zipfile.ZipFile(backup_path) as backup:
        assert backup.testzip() is None
        manifest = json.loads(backup.read('cubeon-workspace.json'))
        assert manifest['state']['trash'][0]['name'] == 'Imported fixture'
        assert backup.read('packs/0/extras/data.bin') == bytes([0, 255, 42, 19])
    before = page.evaluate('CB.D.projects.length')
    page.locator('#workspaceImport').set_input_files(str(backup_path))
    page.locator('#appDialogAccept').click()
    page.wait_for_function('n=>CB.D.projects.length===n*2', arg=before)
    assert page.evaluate('new Set(CB.D.projects.concat(CB.D.trash).map(p=>p.id)).size===CB.D.projects.length+CB.D.trash.length')
    assert page.evaluate('''async()=>{
      const p=CB.D.trash.find(p=>p.name==='Imported fixture'&&p.assetId!=='fixtureasset');
      return Array.from((await LocalStore.getFiles(p.assetId))['extras/data.bin']);
    }''') == [0, 255, 42, 19]
    print('PASS: real workspace ZIP, independent archive validation, merge restore, binary files, unique IDs', flush=True)

    # Invalid backups must leave data unchanged; atomic storage failure keeps D unchanged.
    before_ids = page.evaluate('CB.D.projects.map(p=>p.id)')
    failures = page.evaluate('''async()=>{
      const blob=await Workspace.buildBackup(),b=await Workspace.inspectBackup(blob);
      const commit=LocalStore.commitWorkspace;LocalStore.commitWorkspace=async()=>{throw Error('simulated storage full')};
      let failed=false;try{await Workspace.restoreBackup(b,false)}catch(e){failed=e.message==='simulated storage full'}finally{LocalStore.commitWorkspace=commit}
      const files=fflate.unzipSync(new Uint8Array(await blob.arrayBuffer()));
      const data=JSON.parse(new TextDecoder().decode(files['cubeon-workspace.json']));
      data.state.projects[0].id='p"><img src=x onerror=alert(1)>';
      files['cubeon-workspace.json']=new TextEncoder().encode(JSON.stringify(data));
      let invalid=false;try{await Workspace.inspectBackup(await BenchArchive.write(files))}catch(e){invalid=true}
      return {failed,invalid};
    }''')
    assert failures == {'failed': True, 'invalid': True}
    assert before_ids == page.evaluate('CB.D.projects.map(p=>p.id)')
    print('PASS: failed restores and invalid backups preserve current projects', flush=True)

    page.keyboard.press('Control+k')
    page.locator('#commandSearch').fill('Workshop pack')
    page.locator('#commandResults button').first.click()
    page.wait_for_function('document.querySelector("#ed").classList.contains("show")')
    page.locator('#edBack').click()
    page.keyboard.press('F1')
    assert 'Copy / cut / paste' in page.locator('#shortcutTable').inner_text()
    page.keyboard.press('Escape')
    page.screenshot(path=str(artifacts / 'desktop-projects.png'))
    print('PASS: keyboard quick actions, project search, shortcuts drawer, and focus return', flush=True)

    # Restart the app while completely offline and open a texture never requested.
    page.evaluate('async()=>{await CB.save();await LocalStore.flush()}')
    cdp.send('Network.setBypassServiceWorker', {'bypass': False})
    context.set_offline(True)
    page.reload(wait_until='domcontentloaded')
    page.wait_for_function('window.CB && window.Ed && document.querySelector("#app").classList.contains("on")')
    assert page.evaluate('CB.D.projects.length') == before * 2
    page.evaluate('async id=>{await CB.ready;await Ed.open(CB.find(id))}', pack_id)
    texture(page, 'block/stone')
    assert pixel(page) == [204, 34, 119, 255]
    texture(page, 'item/wooden_hoe')
    assert page.locator('#ec').evaluate('cv=>cv.width') == 16
    assert page.locator('[data-t="depth"]').is_visible()
    choose_color(page, '#33EE77')
    choose_tool(page, 'pencil')
    draw(page, [0, 0])
    assert pixel(page) == [51, 238, 119, 255]
    page.locator('#layersTab').click()
    page.locator('#layerAdd').click()
    assert page.locator('[data-layer-depth]').count() == 0
    choose_color(page, '#F04488')
    choose_tool(page, 'pencil')
    draw(page, [1, 1])
    paint_depth(page, [1, 1])
    page.locator('#previewTab').click()
    page.wait_for_function('document.querySelector("#pvW .pv-face-front[data-relief-pixel]")')
    assert page.locator('#pvW .pv-face-back[data-relief-pixel]').count() > 0
    with page.expect_download() as offline_download:
        page.locator('#edExport').click()
    offline_download.value.save_as(artifacts / 'offline-pack.zip')
    with zipfile.ZipFile(artifacts / 'offline-pack.zip') as backup:
        assert 'assets/minecraft/textures/item/wooden_hoe.png' in backup.namelist()
        item_model = json.loads(backup.read('assets/minecraft/models/item/wooden_hoe.json'))
        assert item_model['display']['thirdperson_righthand']['rotation'] == [0, -90, 55]
        assert any('north' in element.get('faces', {}) and 'south' in element.get('faces', {}) for element in item_model['elements'])
        assert backup.testzip() is None
    page.screenshot(path=str(artifacts / 'offline-editor.png'))
    print('PASS: offline page reload, reopened edits, unvisited vanilla texture, painting, playable pack download', flush=True)
    context.set_offline(False)
    # Preview stays pinned when the texture tabs overflow.
    for identifier in ['block/dirt','block/oak_log','block/diamond_ore','block/andesite','block/granite','block/sand','block/gravel','block/coal_ore','block/iron_ore','block/gold_ore','block/copper_ore','block/emerald_ore','block/netherrack','block/soul_sand','block/obsidian']:
        texture(page, identifier)
    assert page.locator('#textureTabs').evaluate('''strip=>{
      const active=strip.querySelector('[aria-selected=true]').parentElement;
      return strip.scrollLeft>0 && active.offsetLeft+active.offsetWidth<=strip.scrollLeft+strip.clientWidth+1;
    }''')
    preview_box=page.locator('#previewTab').bounding_box()
    assert preview_box['x']+preview_box['width']<=1440
    assert page.locator('#editedToday').inner_text() == '6 textures edited today'
    editor_radii = page.evaluate('''()=>{
      const radius=selector=>getComputedStyle(document.querySelector(selector)).borderRadius;
      return [radius('.ed [data-t="pencil"]'),radius('.ed #edExport'),radius('.ed .tab'),radius('.ed .tool-dock .tool-group')];
    }''')
    assert editor_radii == ['0px'] * 4, editor_radii
    texture(page, 'block/oak_door_bottom')
    assert page.locator('[data-t="depth"]').is_visible()
    assert page.evaluate('id=>!MinecraftTextures.reliefModel(MinecraftTextures.resolve(id))', 'block/oak_door_bottom')
    page.locator('#layersTab').click()
    page.locator('#layerAdd').click()
    choose_color(page, '#F04488')
    choose_tool(page, 'pencil')
    draw(page, [1, 1])
    paint_depth(page, [1, 1])
    page.locator('#previewTab').click()
    page.wait_for_function('document.querySelector("#pvW .pv-face[data-relief-pixel]")')
    print('PASS: static item depth exports on both sides; special block textures show depth in the 3D preview', flush=True)
    assert page.locator('html').get_attribute('data-theme') == 'dark'
    page.wait_for_function('getComputedStyle(document.querySelector("#edWrap")).backgroundColor==="rgb(32, 38, 33)"')
    page.screenshot(path=str(artifacts / 'dark-editor.png'))
    print('PASS: pinned 3D preview with overflowing texture tabs, unique daily texture count, dark transparency checkerboard', flush=True)
    page.locator('#edBack').click()
    project_card_radius = page.locator('#v-home .pc').first.evaluate('e=>getComputedStyle(e).borderRadius')
    assert project_card_radius == '0px', project_card_radius
    project_card_padding = page.locator('#v-home .pi').first.evaluate('''e=>{
      const style=getComputedStyle(e);
      return [style.paddingTop,style.paddingRight,style.paddingBottom,style.paddingLeft];
    }''')
    assert project_card_padding == ['12px','16px','12px','16px'], project_card_padding
    page.locator('[data-go="settings"]').first.click()
    page.set_viewport_size({'width': 390, 'height': 844})
    page.locator('[data-settings="profile"]').click()
    page.screenshot(path=str(artifacts / 'mobile-settings.png'))
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'), page.evaluate('Array.from(document.querySelectorAll("body *")).filter(e=>e.getBoundingClientRect().right>innerWidth+1&&getComputedStyle(e).display!=="none").slice(0,20).map(e=>[e.tagName,e.id,e.className,e.getBoundingClientRect().width,e.getBoundingClientRect().right])')
    page.locator('[data-settings="backups"]').click()
    page.locator('#restoreWorkspace').scroll_into_view_if_needed()
    page.locator('#workspaceImport').set_input_files(str(backup_path))
    page.locator('#appDialog').wait_for()
    box = page.locator('#appDialog').bounding_box()
    assert box['x'] >= 0 and box['x'] + box['width'] <= 390
    page.screenshot(path=str(artifacts / 'mobile-restore.png'))
    page.locator('#appDialogCancel').click()
    print('PASS: mobile settings and backup review fit a 390px viewport', flush=True)
    if page.locator('#workspaceTaskClose').is_visible():
        page.locator('#workspaceTaskClose').click()
    page.evaluate('CB.newProject({type:"pack",texture:"block/stone"})')
    page.locator('#mn').fill('Animation basics')
    page.locator('#mcreate').click()
    page.wait_for_function('document.querySelector("#edName").textContent==="Animation basics" && document.querySelector("#edArea").style.display!=="none" && document.querySelector("#edPath").textContent!==""')
    assert page.locator('#edFit').is_visible()
    source = pixel(page)
    page.locator('#edR').click()
    page.locator('#animationTab').click()
    page.locator('#animCreate').click()
    page.wait_for_function('document.querySelectorAll("#animFrames .anim-row").length===2')
    assert page.locator('#edAnimation').is_visible()
    assert page.locator('#animPlay').is_visible() and page.locator('#animSeconds').is_visible()
    assert page.locator('#animTime').is_hidden() and page.locator('#animRemove').is_hidden()
    page.locator('#animSeconds').fill('0.25')
    page.locator('#animSeconds').press('Tab')
    assert page.locator('#animTime').input_value() == '5'
    page.locator('#animSeconds').fill('0.12')
    page.locator('#animSeconds').press('Tab')
    assert page.locator('#animSeconds').input_value() == '0.1' and page.locator('#animTime').input_value() == '2'
    page.locator('#edUndo').click()
    assert page.locator('#animSeconds').input_value() == '0.25'
    page.locator('#animSeconds').fill('0')
    page.locator('#animSeconds').press('Tab')
    assert page.locator('#animSeconds').input_value() == '0.25' and page.locator('#animTime').input_value() == '5'
    page.locator('#animFrames [data-frame="1"]').click()
    assert page.locator('#edRight').evaluate('e=>e.inert')
    assert page.locator('#canvasDocumentMeta').inner_text() == 'Editing frame 2 of 2'
    assert pixel(page) == source
    page.locator('#edR').click()
    page.locator('[data-anim-action="add"]').click()
    assert page.locator('#animFrames .anim-row').count() == 3
    page.locator('#edR').click()
    page.locator('#edUndo').click()
    page.locator('#edR').click()
    assert page.locator('#animFrames .anim-row').count() == 2
    page.locator('#animPlay').click()
    page.wait_for_function('document.querySelector("#edAnimation").dataset.playingFrame==="1"')
    assert pixel(page) == source
    page.locator('#animPlay').click()
    page.screenshot(path=str(artifacts / 'mobile-animation-basics.png'))
    print('PASS: mobile Create animation, seconds-to-ticks timing, select-and-paint drawer, add-frame undo and pixel-safe playback', flush=True)
    assert not errors, errors
    context.close()


def run_logout(browser, url, artifacts):
    context = browser.new_context(viewport={'width': 1440, 'height': 900})
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(url, wait_until='domcontentloaded')
    page.wait_for_function('window.CB && window.Ed')
    page.evaluate('async()=>{await CB.ready;CB.D.set.calm=true;await enterApp({name:"Builder"})}')
    page.locator('#app.on').wait_for()
    page.wait_for_function('navigator.serviceWorker.controller && document.querySelector("#connectionBadge").dataset.ready==="true"', timeout=30000)
    page.locator('#home-grid .first-project').click()
    page.locator('#mn').fill('Keep after logout')
    page.locator('#mcreate').click()
    page.wait_for_function('document.querySelector("#ed").classList.contains("show") && document.querySelector("#edArea").style.display!=="none" && document.querySelector("#edName").textContent==="Keep after logout" && document.querySelector("#edPath").textContent!==""')
    choose_color(page, '#CC2277')
    draw(page, [0, 0])
    assert pixel(page) == [204, 34, 119, 255]
    page.locator('#edBack').click()
    page.locator('[data-go="settings"]').first.click()
    for section in ['profile', 'appearance', 'editor', 'workspace', 'offline', 'backups', 'trash']:
        page.locator('[data-settings="' + section + '"]').click()
        assert page.get_by_role('button', name='Log out', exact=True).is_visible()
    page.locator('[data-settings="profile"]').click()
    page.screenshot(path=str(artifacts / 'settings-logout.png'))
    snapshot = page.evaluate('''async()=>{
      const saved=CB.save();await LocalStore.flush();await saved;
      return JSON.parse(JSON.stringify({projects:CB.D.projects,trash:CB.D.trash,
        profile:CB.D.profile,set:CB.D.set,textureActivity:CB.D.textureActivity}));
    }''')
    # A failed save keeps the session open and allows retrying.
    page.evaluate('()=>{window.realSaveState=LocalStore.saveState;LocalStore.saveState=()=>Promise.reject(new Error("Test save failure"))}')
    page.locator('#lo').click()
    page.wait_for_function('document.querySelector("#toast").textContent.includes("could not be saved")')
    assert page.locator('#app.on').is_visible() and page.evaluate('CB.D.signedIn')
    assert page.locator('#lo').is_enabled() and page.locator('#lo').inner_text() == 'Log out'
    page.evaluate('()=>{LocalStore.saveState=realSaveState}')
    # Leaving waits for the save promise, even if storage is slow.
    page.evaluate('''()=>{LocalStore.saveState=state=>realSaveState(state).then(ok=>new Promise(resolve=>{
      window.finishLogoutSave=()=>{LocalStore.saveState=realSaveState;resolve(ok)};
    }))}''')
    page.locator('#lo').click()
    page.wait_for_function('typeof window.finishLogoutSave==="function"')
    assert page.locator('#app.on').is_visible() and page.locator('#lo').is_disabled()
    assert page.locator('#lo').inner_text() == 'Saving…'
    page.evaluate('finishLogoutSave()')
    page.wait_for_function('!document.querySelector("#app").classList.contains("on")')
    page.wait_for_function('document.activeElement===document.querySelector("#guest")')
    context.set_offline(True)
    page.reload(wait_until='domcontentloaded')
    page.evaluate('async()=>{await CB.ready}')
    assert not page.locator('#app').is_visible() and not page.evaluate('CB.D.signedIn')
    assert page.evaluate('({projects:CB.D.projects,trash:CB.D.trash,profile:CB.D.profile,set:CB.D.set,textureActivity:CB.D.textureActivity})') == snapshot
    # The returning welcome button opens the preserved workspace without onboarding.
    page.locator('#guest').click()
    page.locator('#app.on').wait_for()
    page.locator('#usr').click()
    assert page.locator('#pop').get_by_role('button', name='Log out', exact=True).is_visible()
    page.screenshot(path=str(artifacts / 'profile-logout.png'))
    page.locator('#pop').get_by_role('button', name='Log out', exact=True).click()
    page.wait_for_function('!document.querySelector("#app").classList.contains("on")')
    page.set_viewport_size({'width': 390, 'height': 844})
    page.locator('#guest').click()
    page.locator('#app.on').wait_for()
    page.locator('[data-go="settings"]').first.click()
    assert page.locator('#lo').is_visible()
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    page.screenshot(path=str(artifacts / 'mobile-settings-logout.png'))
    page.locator('#avb').click()
    page.locator('#pop').get_by_role('button', name='Log out', exact=True).click()
    page.wait_for_function('!document.querySelector("#app").classList.contains("on")')
    page.reload(wait_until='domcontentloaded')
    page.evaluate('async()=>{await CB.ready}')
    assert not page.locator('#app').is_visible() and not page.evaluate('CB.D.signedIn')
    assert page.evaluate('CB.D.projects') == snapshot['projects']
    assert not errors, errors
    context.close()
    print('PASS: visible Settings/profile logout on desktop/mobile, pending-save wait, failure retry, offline reload stays logged out and preserves edits/preferences', flush=True)


def run_animation_frames(browser, url, artifacts):
    context = browser.new_context(viewport={'width': 1440, 'height': 900}, accept_downloads=True, has_touch=True)
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(url, wait_until='domcontentloaded')
    page.wait_for_function('window.CB && window.Ed && window.Workspace')
    page.evaluate('async()=>{await CB.ready;CB.D.set.calm=true;await enterApp({name:"Animator"})}')
    fixture = page.evaluate('''async()=>{
      const cv=document.createElement('canvas');cv.width=16;cv.height=64;
      const ctx=cv.getContext('2d');
      ['#DD2233','#22AA44','#2233DD','#BB66CC'].forEach((color,i)=>{ctx.fillStyle=color;ctx.fillRect(0,i*16,16,16)});
      const png=new Uint8Array(await (await new Promise(ok=>cv.toBlob(ok))).arrayBuffer());
      const files={'pack.mcmeta':new TextEncoder().encode(JSON.stringify({pack:{pack_format:34,description:'Animation fixture'}})),
        'assets/minecraft/textures/block/stone.png':png,
        'assets/minecraft/textures/block/stone.png.mcmeta':new TextEncoder().encode(JSON.stringify({texture:{blur:false},animation:{frametime:2,frames:[0,{index:2,time:5},1,{index:0,time:3}]}}))};
      return {zip:Array.from(new Uint8Array(await (await BenchArchive.write(files)).arrayBuffer())),png:Array.from(png),
        pixels:TextureCodec.encode(ctx.getImageData(0,0,16,64)).pixels};
    }''')
    page.locator('#packImport').set_input_files({'name': 'Frame studio.zip', 'mimeType': 'application/zip', 'buffer': bytes(fixture['zip'])})
    page.wait_for_function('document.querySelector("#canvasDocumentMeta").textContent==="Editing frame 1 of 4"')
    project_id = page.evaluate('CB.D.projects[0].id')
    canvas = page.locator('#edC').bounding_box()
    page.locator('#editTab').focus()
    page.keyboard.press('ArrowRight')
    assert page.evaluate('document.activeElement.id') == 'animationTab'
    assert page.locator('#edEdit').is_visible() and page.locator('#edAnimation').is_hidden()
    page.keyboard.press('Enter')
    assert page.locator('#animFrames .anim-row').count() == 4
    assert page.locator('#edRight #animPreview').is_visible()
    assert page.locator('#edC').bounding_box() == canvas
    assert page.locator('#animTime').is_hidden() and page.locator('#animAllTime').is_hidden()
    page.screenshot(path=str(artifacts / 'simple-animation.png'))
    assert pixel(page) == [221, 34, 51, 255]
    page.locator('#canvasCompare').click()
    page.locator('#compareSplit').wait_for()
    original_frame = page.locator('#compareOriginal')
    read_pixel = 'cv=>Array.from(cv.getContext("2d").getImageData(0,0,1,1).data)'
    assert original_frame.evaluate(read_pixel) == [221, 34, 51, 255]
    page.locator('#animFrames [data-frame="1"]').click()
    assert original_frame.evaluate(read_pixel) == [34, 51, 221, 255]
    page.locator('[data-anim-view="sheet"]').evaluate('button=>button.click()')
    assert original_frame.evaluate('cv=>[cv.width,cv.height]') == [16, 64]
    page.locator('#animFrames [data-frame="0"]').click()
    page.locator('#canvasCompare').click()
    tools = page.locator('#edRight').bounding_box()
    assert tools['x'] == canvas['x'] + canvas['width']
    assert tools['x'] + tools['width'] == 1440
    assert canvas['width'] >= 320
    # Returning to Edit stops playback and keeps the texture and frame rows mounted.
    frame = page.locator('#animFrames [data-frame="0"]').element_handle()
    page.locator('#animPlay').click()
    page.locator('#editTab').click()
    assert page.locator('#edAnimation').is_hidden()
    assert page.locator('#animPlay').get_attribute('aria-pressed') == 'false'
    assert page.locator('#edC').bounding_box() == canvas
    assert pixel(page) == [221, 34, 51, 255]
    page.locator('#animationTab').click()
    assert frame.evaluate("button=>button===document.querySelector('#animFrames [data-frame=\"0\"]')")
    page.locator('#edBack').click()
    page.evaluate('id=>Ed.open(CB.find(id))', project_id)
    page.wait_for_function('document.querySelector("#edArea").style.display!=="none"')
    assert page.locator('#edEdit').is_visible()
    page.locator('#animationTab').click()
    assert page.locator('#edAnimation').is_visible()
    # Tools stay at the right edge; its divider resizes only that sidebar.
    tools = page.locator('#edRight').bounding_box()
    handle = page.locator('#resize-right').bounding_box()
    assert handle['x'] + 4 == tools['x']
    page.mouse.move(handle['x']+4, handle['y']+100)
    page.mouse.down()
    page.mouse.move(handle['x']-28, handle['y']+100, steps=8)
    page.mouse.up()
    assert page.locator('#edRight').evaluate('e=>e.getBoundingClientRect().width') == tools['width'] + 32
    page.locator('#resize-right').dblclick()
    page.evaluate('()=>{CB.D.set.calm=false;CB.renderAll()}')
    underline = "e=>getComputedStyle(e,'::after').transitionDuration"
    assert page.locator('#editorPanelTabs').evaluate(underline) == '0.2s'
    page.evaluate('''()=>{
      for(const id of ['editTab','animationTab','editTab','animationTab'])document.getElementById(id).click();
    }''')
    assert page.locator('#editorPanelTabs [aria-selected=true]').get_attribute('id') == 'animationTab'
    assert page.locator('#edC').bounding_box() == canvas
    page.emulate_media(reduced_motion='reduce')
    assert page.evaluate('Motion.reduced()')
    assert page.locator('#editorPanelTabs').evaluate(underline) == '0s'
    page.emulate_media(reduced_motion='no-preference')
    assert page.locator('#animFrames [data-frame="1"] small').inner_text() == '0.25 s'
    assert page.locator('#animFrames [data-frame="1"] canvas').evaluate('cv=>Array.from(cv.getContext("2d").getImageData(32,32,1,1).data)') == [34, 51, 221, 255]
    page.locator('#animFrames [data-frame="1"]').click()
    assert page.locator('#canvasDocumentMeta').inner_text() == 'Editing frame 2 of 4'
    assert page.locator('#animSeconds').input_value() == '0.25'
    handle = page.locator('#animFrames .anim-drag[data-step="1"]').bounding_box()
    target = page.locator('#animFrames .anim-drag[data-step="3"]').bounding_box()
    page.mouse.move(handle['x'] + handle['width']/2, handle['y'] + handle['height']/2)
    page.mouse.down()
    page.mouse.move(target['x'] + target['width']/2, target['y'] + target['height']/2, steps=15)
    page.mouse.up()
    assert page.locator('#animFrames').evaluate('e=>Array.from(e.querySelectorAll(".anim-row")).some(row=>row.getAnimations().length>0)')
    page.wait_for_function('Array.from(document.querySelectorAll("#animFrames .anim-row")).every(row=>row.getAnimations().length===0)')
    page.evaluate('()=>{CB.D.set.calm=true;CB.renderAll()}')
    expected = [0, 1, {'index': 0, 'time': 3}, {'index': 2, 'time': 5}]
    assert page.evaluate('id=>CB.find(id).animations["block/stone"].frames', project_id) == expected
    assert pixel(page) == [34, 51, 221, 255]
    assert page.evaluate('id=>CB.find(id).edits["block/stone"].pixels', project_id) == fixture['pixels']
    assert not page.locator('#animFrames').evaluate('e=>e.classList.contains("is-reordering")')
    page.locator('#edUndo').click()
    assert page.locator('#animFrames [data-frame="1"] small').inner_text() == '0.25 s'
    assert pixel(page) == [34, 51, 221, 255]
    page.locator('#edRedo').click()
    page.locator('#animFrames .anim-drag[data-step="3"]').focus()
    page.keyboard.press('Alt+ArrowUp')
    assert page.locator('#animFrames [data-frame="2"]').get_attribute('aria-pressed') == 'true'
    page.locator('.animation-options summary').click()
    page.locator('#animTime').fill('7')
    page.locator('#animTime').press('Tab')
    assert page.locator('#animFrames [data-frame="2"] small').inner_text() == '0.35 s'
    # Cancelled drags leave the sequence untouched.
    before_cancel = page.evaluate('id=>CB.find(id).animations["block/stone"].frames', project_id)
    handle = page.locator('#animFrames .anim-drag[data-step="2"]').bounding_box()
    page.mouse.move(handle['x']+12, handle['y']+28)
    page.mouse.down()
    page.mouse.move(handle['x']+12, handle['y']-100, steps=8)
    page.locator('#animFrames').dispatch_event('pointercancel')
    page.mouse.up()
    assert page.evaluate('id=>CB.find(id).animations["block/stone"].frames', project_id) == before_cancel
    page.evaluate('()=>document.documentElement.setAttribute("data-theme","dark")')
    page.screenshot(path=str(artifacts / 'animation-frame-rail.png'))
    with page.expect_download() as download:
        page.locator('#edExport').click()
    export_path = artifacts / 'animation-frames.zip'
    download.value.save_as(export_path)
    import io
    import zipfile
    from PIL import Image
    with zipfile.ZipFile(export_path) as archive:
        metadata = json.loads(archive.read('assets/minecraft/textures/block/stone.png.mcmeta'))
        assert metadata['animation']['frames'] == before_cancel
        assert metadata['texture'] == {'blur': False}
        with Image.open(io.BytesIO(archive.read('assets/minecraft/textures/block/stone.png'))) as exported, Image.open(io.BytesIO(bytes(fixture['png']))) as source:
            assert exported.size == source.size and exported.convert('RGBA').tobytes() == source.convert('RGBA').tobytes()
    page.locator('#edBack').click()
    page.evaluate('id=>Ed.open(CB.find(id))', project_id)
    page.wait_for_function('document.querySelector("#edArea").style.display!=="none"')
    page.locator('#animationTab').click()
    assert page.locator('#animFrames [data-frame="2"] small').inner_text() == '0.35 s'
    assert pixel(page) == [34, 51, 221, 255]
    # Existing 3D depth must not silently disappear when animation is created.
    page.locator('.animation-options').evaluate('e=>{if(!e.open)e.querySelector("summary").click()}')
    page.locator('#animToggle').click()
    assert page.locator('#animCreate').is_visible()
    page.locator('#layersTab').click()
    assert page.locator('#layersTab').inner_text() == 'Layers'
    paint_depth(page, [0, 0], 1.375)
    def depths():
        return page.evaluate('id=>CB.find(id).textureLayers["block/stone"].layers[0].depthFrames', project_id)
    assert depths()[0][0] == 1.375
    page.locator('#animationTab').click()
    page.locator('#animCreate').click()
    assert page.locator('#animBody').is_visible()
    assert page.evaluate('id=>CB.find(id).animations["block/stone"].frames.length', project_id) == 2
    assert depths()[0][0] == 1.375
    page.locator('#edUndo').click()
    assert not page.evaluate('id=>!!CB.find(id).animations["block/stone"]?.frames', project_id)
    assert depths()[0][0] == 1.375
    page.locator('#edUndo').click()
    assert depths() is None
    page.locator('#edUndo').click()
    assert page.locator('#animFrames [data-frame="2"] small').inner_text() == '0.35 s'
    print('PASS: animation preserves layer depth and undo restores both states', flush=True)
    for width in (1101, 950):
        page.set_viewport_size({'width': width, 'height': 900})
        canvas = page.locator('#edC').bounding_box()
        tools = page.locator('#edRight').bounding_box()
        assert canvas['width'] >= 320 and canvas['x'] + canvas['width'] == tools['x']
        assert tools['x'] + tools['width'] == width
    page.set_viewport_size({'width': 390, 'height': 844})
    assert page.locator('#edRight').evaluate('e=>e.inert')
    page.locator('#edR').click()
    page.wait_for_function('document.querySelector("#edRight").getBoundingClientRect().right<=390')
    assert page.locator('#edAnimation').is_visible()
    assert page.locator('#ed').evaluate('e=>e.scrollWidth') <= 390
    page.screenshot(path=str(artifacts / 'mobile-animation-frames.png'))
    page.keyboard.press('Escape')
    assert page.locator('#edR').get_attribute('aria-expanded') == 'false'
    page.locator('#edR').click()
    page.locator('.animation-options').evaluate('e=>{if(!e.open)e.querySelector("summary").click()}')
    page.locator('#animToggle').click()
    assert page.locator('#animBody').is_hidden() and page.locator('#animCreate').is_visible()
    assert page.locator('#ec').evaluate('e=>e.width===16&&e.height===16')
    disabled = page.evaluate('''async id=>{
      const bytes=new Uint8Array(await (await ResourcePacks.buildZip(CB.find(id))).arrayBuffer());
      const files=await BenchArchive.read(bytes);
      return JSON.parse(new TextDecoder().decode(files['assets/minecraft/textures/block/stone.png.mcmeta']));
    }''', project_id)
    assert disabled == {'texture': {'blur': False}}
    assert not errors, errors
    context.close()
    print('PASS: shared tools panel, stable canvas width, playback pause, frame thumbnails/reorder/timing/undo/export, and compact tools drawer', flush=True)
    print('PASS: arrow-key panel navigation, rapid tab switching, gliding frame reorder, and reduced motion', flush=True)


def run_keyboard(browser, url, artifacts):
    context = browser.new_context(viewport={'width':1440,'height':900})
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.goto(url, wait_until='domcontentloaded')
    page.wait_for_function('window.CB && window.Ed')
    page.evaluate('async()=>{await CB.ready;CB.D.set.calm=true;await enterApp({name:"Keyboard artist"})}')
    page.locator('#home-grid .first-project').click()
    page.locator('#mn').fill('Keyboard studio')
    page.locator('#mcreate').click()
    page.wait_for_function('document.querySelector("#edName").textContent==="Keyboard studio" && document.querySelector("#edArea").style.display!=="none"')
    dock = page.locator('#edTools')
    active_tool = dock.locator('[aria-pressed=true]')
    original = pixel(page)
    page.locator('#ec').focus()
    for number, tool in enumerate(('pencil', 'eraser', 'fill', 'select', 'pick', 'line', 'rect', 'ellipse'), 1):
        page.keyboard.press(str(number))
        assert active_tool.get_attribute('data-t') == tool
        assert active_tool.get_attribute('aria-keyshortcuts').split()[0] == str(number)
    search = page.locator('#edQ')
    search.press('6')
    search.press('Shift+n')
    assert search.input_value().lower() == '6n' and active_tool.get_attribute('data-t') == 'ellipse'
    search.fill('')

    page.locator('#edCat').select_option('block')
    page.locator('#ec').focus()
    current_page = page.locator('#edPager [aria-current=true]')
    page.keyboard.press('.')
    assert current_page.inner_text() == '2'
    page.keyboard.press(',')
    assert current_page.inner_text() == '1'
    for key, selector in [('x', '#mirrorHorizontal'), ('y', '#mirrorVertical')]:
        page.keyboard.press(f'Shift+{key}')
        assert page.locator(selector).get_attribute('aria-checked') == 'true'
        page.keyboard.press(f'Shift+{key}')
        assert page.locator(selector).get_attribute('aria-checked') == 'false'
    canvas = page.locator('#edArea').bounding_box()
    page.locator('#editTab').focus()
    assert page.locator('#vectorTab').count() == 0
    page.keyboard.press('End')
    page.keyboard.press('Enter')
    assert page.locator('#layersTab').get_attribute('aria-selected') == 'true'
    page.keyboard.press('ArrowLeft')
    page.keyboard.press('Enter')
    assert page.locator('#animationTab').get_attribute('aria-selected') == 'true'
    page.keyboard.press('ArrowRight')
    page.keyboard.press('Enter')
    assert page.locator('#layersTab').get_attribute('aria-selected') == 'true'
    assert page.locator('#edLayers #layerPanel').is_visible()
    assert page.locator('#edEdit').is_hidden() and page.locator('#edPv').is_hidden()
    assert page.locator('#edTabs #previewTab').get_attribute('aria-selected') == 'false'
    assert page.locator('#edArea').bounding_box() == canvas
    layers = page.locator('#textureLayers [role=listitem]')
    page.keyboard.press('Shift+n')
    assert layers.count() == 2 and pixel(page) == original
    page.keyboard.press('Control+z')
    assert layers.count() == 1 and pixel(page) == original
    page.locator('#editTab').click()
    page.keyboard.press('b')
    assert active_tool.get_attribute('data-t') == 'pencil'
    print('PASS: numbered tools, typing guards, texture pages, mirror shortcuts, and undoable layer creation', flush=True)

    page.locator('#ec').focus()
    page.keyboard.press('Shift+a')
    page.locator('#animFrames [data-frame="1"]').click()
    page.locator('#animSeconds').fill('0.35')
    page.locator('#animSeconds').press('Tab')
    assert page.locator('#animFrames [data-frame="1"] small').inner_text() == '0.35 s'
    page.locator('#editTab').click()
    choose_color(page, '#2233DD')
    draw(page, [0,0])
    choose_tool(page, 'eraser')
    draw(page, [1,1])
    choose_tool(page, 'pencil')
    copied = page.locator('#ec').evaluate('cv=>Array.from(cv.getContext("2d").getImageData(0,0,cv.width,cv.height).data)')
    page.locator('#animationTab').click()
    page.locator('#animFrames [data-frame="1"]').click()
    page.keyboard.press('Meta+c')
    page.keyboard.press('Control+d')
    assert page.locator('#animFrames [data-frame]').count() == 3
    assert page.locator('#animSeconds').input_value() == '0.35'
    assert page.locator('#ec').evaluate('cv=>Array.from(cv.getContext("2d").getImageData(0,0,cv.width,cv.height).data)') == copied
    # Delete is one metadata/pixel undo, then paste uses a detached clipboard.
    page.keyboard.press('Delete')
    assert page.locator('#animFrames [data-frame]').count() == 2
    page.keyboard.press('Control+z')
    assert page.locator('#animFrames [data-frame]').count() == 3
    page.keyboard.press('Control+v')
    assert page.locator('#animFrames [data-frame]').count() == 4
    assert page.locator('#animSeconds').input_value() == '0.35'
    page.locator('#editTab').click()
    choose_color(page, '#FFAA22')
    draw(page, [0,0])
    assert page.evaluate('document.activeElement.id') == 'ec'
    page.keyboard.press('Shift+f')
    assert page.locator('#animationTab').get_attribute('aria-selected') == 'true'
    page.locator('#animFrames [data-frame="1"]').click()
    assert pixel(page) == [34,51,221,255], 'A pasted frame shared source pixels'
    page.keyboard.press('Control+x')
    assert page.locator('#animFrames [data-frame]').count() == 3
    page.keyboard.press('Control+v')
    assert page.locator('#animFrames [data-frame]').count() == 4 and pixel(page) == [34,51,221,255]
    page.keyboard.press('Home')
    assert page.locator('#animFrames [data-frame="0"]').get_attribute('aria-pressed') == 'true'
    page.keyboard.press('End')
    assert page.locator('#animFrames [data-frame="3"]').get_attribute('aria-pressed') == 'true'
    page.keyboard.press('Alt+ArrowUp')
    assert page.locator('#animFrames [data-frame="2"]').get_attribute('aria-pressed') == 'true'
    count = page.locator('#animFrames [data-frame]').count()
    page.locator('#animSeconds').focus()
    page.keyboard.press('Control+a')
    page.keyboard.press('Delete')
    assert page.locator('#animFrames [data-frame]').count() == count
    page.locator('#animSeconds').fill('0.35')
    page.locator('#animSeconds').press('Tab')
    page.locator('#ec').focus()
    page.keyboard.press('PageDown')
    page.keyboard.press('Shift+Space')
    assert page.locator('#animPlay').get_attribute('aria-pressed') == 'true'
    page.keyboard.press('Shift+Space')
    assert page.locator('#animPlay').get_attribute('aria-pressed') == 'false'
    page.keyboard.press('h')
    assert page.locator('#canvasPan').get_attribute('aria-pressed') == 'true'
    page.keyboard.press('h')
    page.keyboard.down('Space')
    assert page.locator('#canvasPan').get_attribute('aria-pressed') == 'true'
    page.keyboard.up('Space')
    assert page.locator('#canvasPan').get_attribute('aria-pressed') == 'false'
    page.keyboard.press('Shift+g')
    assert page.locator('#canvasGrid').get_attribute('aria-pressed') == 'false'
    page.keyboard.press('f')
    page.keyboard.press('c')
    assert page.locator('#colorChooser').is_visible()
    page.keyboard.press('Escape')
    page.locator('#ec').focus()
    page.keyboard.press('p')
    page.wait_for_function('document.querySelector("#pvW .pv-face") && !document.querySelector("#pvT").textContent.includes("Loading")')
    assert page.locator('#previewTab').get_attribute('aria-selected') == 'true'
    assert page.locator('#edPv #pvReset').is_visible()
    assert page.locator('#edLayers #textureLayers').is_visible()
    transform = page.locator('#pvW').get_attribute('style')
    page.keyboard.press('ArrowLeft')
    assert page.locator('#pvW').get_attribute('style') != transform
    page.keyboard.press('p')
    page.wait_for_function('document.querySelector("#edArea").style.display!=="none"')
    assert page.locator('#animationTab').get_attribute('aria-selected') == 'true'
    page.locator('#ec').focus()
    page.keyboard.press('Control+f')
    assert page.evaluate('document.activeElement.id') == 'edQ'
    page.locator('#ec').focus()
    page.keyboard.press('F1')
    ellipse_help = page.locator('#shortcutTable .shortcut-row').filter(has=page.get_by_text('Ellipse', exact=True))
    assert ellipse_help.locator('kbd').inner_text() == '8 / O'
    page.locator('#shortcutSearch').fill('frame')
    assert page.locator('.shortcut-row:visible').count() >= 8
    assert page.locator('.shortcut-row:visible').filter(has_text='Save now').count() == 0
    page.screenshot(path=str(artifacts / 'keyboard-shortcuts.png'))
    page.set_viewport_size({'width':390,'height':844})
    page.screenshot(path=str(artifacts / 'mobile-keyboard-shortcuts.png'))
    assert page.locator('#shortcutContent').evaluate('e=>e.scrollWidth<=e.clientWidth')
    page.keyboard.press('Escape')
    page.locator('#shortcutDrawer').wait_for(state='hidden')
    assert page.evaluate('document.activeElement.id') == 'ec'
    assert not errors, errors
    context.close()
    print('PASS: frame copy/cut/paste/duplicate/delete with timing and independent pixels, Undo, keyboard navigation, input guards, canvas tools, 3D controls, searchable shortcuts and focus return', flush=True)


def run_layered_animation(browser, url, artifacts):
    import io
    import zipfile
    from PIL import Image
    page=browser.new_page(viewport={'width':1440,'height':900},accept_downloads=True)
    errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
    page.goto(url)
    page.wait_for_function('window.Ed&&window.CB')
    project=page.evaluate('''async()=>{
      await CB.ready;await enterApp({name:'Layer animator'});CB.D.set.calm=true;
      const cv=document.createElement('canvas');cv.width=cv.height=16;
      const c=cv.getContext('2d');c.fillStyle='#553311';c.fillRect(0,0,16,16);
      const base=TextureCodec.encode(c.getImageData(0,0,16,16));
      c.clearRect(0,0,16,16);c.fillStyle='#22cc55';c.fillRect(2,2,5,5);
      const top=TextureCodec.encode(c.getImageData(0,0,16,16));
      const p={id:'layer-animation-test',name:'Layer animation',type:'pack',size:16,texture:'block/stone',edits:{'block/stone':base},textureLayers:{'block/stone':{activeLayerId:'ltop',layers:[
        {id:'base',name:'Base',visible:true,opacity:1,depth:0,pixels:base},
        {id:'ltop',name:'Raised',visible:true,opacity:1,depth:1,mirrorDepth:true,pixels:top}]}}};
      CB.D.projects.push(p);await CB.save();await Ed.open(p);return p.id;
    }''')
    assert page.locator('#vectorTab').count()==0
    page.locator('#animationTab').click();page.locator('#animCreate').click()
    page.wait_for_function('CB.find("layer-animation-test").animations["block/stone"].frames.length===2')
    page.locator('#animFrames [data-frame="1"]').click()
    page.locator('#editTab').click();page.locator('#edHex').fill('#ee3344');page.locator('#ec').focus()
    draw(page,[3,3])
    page.locator('#animationTab').click();page.locator('[data-anim-action="add"]').click()
    assert page.evaluate('CB.find("layer-animation-test").textureLayers["block/stone"].layers.every(l=>l.pixels.h===48&&l.depth===(l.id==="base"?0:1))')
    page.locator('#animFrames [data-frame="0"]').click()
    assert pixel(page,3,3)==[34,204,85,255]
    page.locator('#animFrames [data-frame="1"]').click()
    assert pixel(page,3,3)==[238,51,68,255],pixel(page,3,3)
    page.locator('#previewTab').click()
    page.wait_for_selector('[data-relief-pixel]')
    page.screenshot(path=str(artifacts / 'animated-relief.png'))
    with page.expect_download() as down:page.locator('#edExport').click()
    path=artifacts / 'animated-relief.zip';down.value.save_as(path)
    with zipfile.ZipFile(path) as archive:
     assert 'assets/minecraft/models/block/stone.json' in archive.namelist()
     layer=[n for n in archive.namelist() if '/cubeon_relief/' in n and n.endswith('ltop.png')][0]
     meta=json.loads(archive.read(layer+'.mcmeta'))['animation'];assert len(meta['frames'])==3
     im=Image.open(io.BytesIO(archive.read(layer))).convert('RGBA')
     assert im.size==(16,48)
     assert im.getpixel((3,3))==(34,204,85,255)
     assert im.getpixel((3,19))==(238,51,68,255)
    page.reload();page.wait_for_function('window.Ed&&window.CB')
    page.evaluate('async()=>{await CB.ready;await Ed.open(CB.find("layer-animation-test"))}')
    page.locator('#layersTab').click();assert page.locator('[data-layer-row]').count()==2
    page.locator('#animationTab').click()
    page.locator('#animFrames [data-frame="1"]').click()
    page.locator('#ec').focus()
    page.keyboard.press('v')
    assert page.locator('#depthMirror').is_checked()
    assert page.locator('#depthBrushOptions').is_visible()
    def maps():
        return page.evaluate('CB.find("layer-animation-test").textureLayers["block/stone"].layers[1].depthFrames')

    paint_depth(page, [3, 3], 2.125, end=[5, 3])
    assert maps()[0] is None and maps()[1][50:55] == [1, 2.125, 2.125, 2.125, 1]
    page.locator('#edUndo').click()
    assert maps() is None
    page.locator('#edRedo').click()
    paint_depth(page, [3, 3], mode='erase')
    assert maps()[1][51] == 0
    page.locator('#edUndo').click()
    paint_depth(page, [4, 4], .75, 'recess')
    page.screenshot(path=str(artifacts / 'depth-brush.png'))
    page.locator('#ec').focus()
    page.keyboard.press('Control+Shift+c')
    page.keyboard.press('Control+Shift+v')
    assert maps()[3] == maps()[1]
    page.keyboard.press('Control+z')
    assert len(maps()) == 2
    page.keyboard.press('Control+d')
    assert maps()[3] == maps()[1]
    page.keyboard.press('Control+z')
    page.locator('#previewTab').click()
    page.wait_for_selector('[data-relief-pixel]')
    with page.expect_download() as down:
        page.locator('#edExport').click()
    path=artifacts / 'depth-frames.zip'
    down.value.save_as(path)
    with zipfile.ZipFile(path) as archive:
        model=json.loads(archive.read('assets/minecraft/models/block/stone.json'))
        assert any(e['to'][1]==18.125 for e in model['elements'])
        assert any(e['to'][1]==15.25 for e in model['elements'])
        sheets=[n for n in archive.namelist() if '/cubeon_relief/' in n and n.endswith('.png')]
        assert len(sheets)==2, sheets
        def alpha(name, x, y):
            with Image.open(io.BytesIO(archive.read(name))) as img:
                return [img.convert('RGBA').getpixel((x,y+16*i))[3] for i in range(3)]
        assert sorted(alpha(n,3,3) for n in sheets)==[[0,255,0],[255,0,255]]
        assert alpha('assets/minecraft/textures/block/cubeon_recess/stone.png',4,4)==[255,0,255]
        for name in sheets:
            assert len(json.loads(archive.read(name+'.mcmeta'))['animation']['frames']) == 3
    page.reload()
    page.wait_for_function('window.Ed&&window.CB')
    page.evaluate('async()=>{await CB.ready;await Ed.open(CB.find("layer-animation-test"))}')
    assert maps()[1][51]==2.125 and maps()[1][68]==-.75
    # HD item, full sheet, independent mirror and later-frame recess.
    page.evaluate("""async()=>{
      Ed.close()
      const p={id:'pdepthitem',name:'Item animation',type:'pack',size:32,texture:'item/ender_pearl',edits:{}}
      CB.D.projects.push(p);await Ed.open(p)
    }""")
    page.locator('#animationTab').click()
    page.locator('#animCreate').click()
    page.locator('.animation-options summary').click()
    page.locator('[data-anim-view="sheet"]').click()
    paint_depth(page, [16, 16], 1.125)
    page.locator('#depthMirror').check()
    paint_depth(page, [16, 48], 2.5, 'recess')
    page.locator('#previewTab').click()
    page.wait_for_selector('[data-relief-pixel]')
    with page.expect_download() as down:
        page.locator('#edExport').click()
    path=artifacts / 'depth-item.zip'
    down.value.save_as(path)
    with zipfile.ZipFile(path) as archive:
        model=json.loads(archive.read('assets/minecraft/models/item/ender_pearl.json'))
        assert any(e['to'][2]==9.625 for e in model['elements'])
        assert any(e['to'][2]==6 for e in model['elements'])
        assert any(e['from'][2]==4.625 for e in model['elements'])
        with Image.open(io.BytesIO(archive.read('assets/minecraft/textures/item/cubeon_recess/ender_pearl.png'))) as img:
            assert img.size==(32,64)
            assert img.convert('RGBA').getpixel((16,16))[3]>0
            assert img.convert('RGBA').getpixel((16,48))[3]==0
    assert not errors,errors
    print('PASS layered animation create, paint, duplicate, depth, mirror, preview, ZIP metadata and pixels, and reload')
    page.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--browser-path')
    parser.add_argument('--url')
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--logout-only', action='store_true', help='Run the session/save/logout regression only')
    selection.add_argument('--image-import-only', action='store_true', help='Run the image importer workflow only')
    selection.add_argument('--animation-only', action='store_true', help='Run animation workflows')
    parser.add_argument('--artifacts', default='/tmp/cubeon-bench-app-checks')
    args = parser.parse_args()
    artifacts = Path(args.artifacts)
    artifacts.mkdir(parents=True, exist_ok=True)
    candidates = [*Path.home().glob('.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell'), *Path.home().glob('.cache/ms-playwright/chromium-*/chrome-linux64/chrome'), Path('/opt/google/chrome/chrome')]
    executable = args.browser_path or next((str(path) for path in candidates if path.exists()), None)
    server = None
    if not args.url:
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=executable, headless=True, args=['--no-sandbox', '--disable-dev-shm-usage', '--disable-crashpad-for-testing'])
            try:
                url = args.url or f'http://127.0.0.1:{server.server_port}/cubeon-bench/workspace.html'
                from image_import_checks import run as run_image_import
                if args.image_import_only:
                    run_image_import(browser, url, artifacts, pixel, texture)
                elif args.animation_only:
                    run_animation_frames(browser, url, artifacts)
                    run_layered_animation(browser, url, artifacts)
                elif args.logout_only:
                    run_logout(browser, url, artifacts)
                else:
                    run(browser, url, artifacts)
                    run_animation_frames(browser, url, artifacts)
                    run_layered_animation(browser, url, artifacts)
                    run_keyboard(browser, url, artifacts)
                    run_image_import(browser, url, artifacts, pixel, texture)
                    run_logout(browser, url, artifacts)
            finally:
                browser.close()
    finally:
        if server:
            server.shutdown()
            server.server_close()
    print('App checks passed. Artifacts:', artifacts)


if __name__ == '__main__':
    main()
