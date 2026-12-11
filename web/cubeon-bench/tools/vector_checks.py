"""Exercise editable curves through real canvas input and the workspace store."""


def run(browser, url, artifacts, read_pixel, texture):
    context = browser.new_context(
        viewport={'width': 1440, 'height': 900}, reduced_motion='reduce',
        has_touch=True, accept_downloads=True, device_scale_factor=2,
    )
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(url, wait_until='domcontentloaded')
    page.wait_for_function('window.Ed && window.Workspace')
    page.evaluate('async()=>{await CB.ready;await enterApp({name:"Vector artist"})}')
    canvas = page.locator('#ec')
    vector_tab = page.locator('#vectorTab')

    def project(name, size):
        page.locator('#homeNew:visible, #home-grid .first-project:visible').first.click()
        page.locator('#mn').fill(name)
        page.locator(f'#msize [data-v="{size}"]').click()
        page.locator('#mcreate').click()
        canvas.wait_for()
        texture(page, 'block/stone')

    for size in (16, 32, 64):
        project(f'{size}px pack', size)
        assert canvas.evaluate('cv=>cv.width') == size
        assert vector_tab.is_hidden()
        page.locator('#editTab').focus()
        page.keyboard.press('End')
        assert page.evaluate('document.activeElement.id') == 'layersTab'
        if size == 64:
            page.evaluate('''async()=>{
              const pack=CB.D.projects[0],id='block/stone',cv=document.querySelector('#ec');
              const ctx=document.createElement('canvas').getContext('2d');
              const vector={kind:'rect',points:[[1,1],[5,5]],fill:'#c13129ff',stroke:null,strokeWidth:1,clip:null};
              BenchVectorPaths.paint(ctx,vector);
              const pixels=TextureCodec.encode(ctx.getImageData(0,0,cv.width,cv.height));
              pack.edits[id]=TextureCodec.encode(cv.getContext('2d').getImageData(0,0,cv.width,cv.height));
              pack.textureLayers={[id]:{activeLayerId:'base',layers:[{id:'base',name:'Saved shape',visible:true,opacity:1,pixels,vector}]}};
              await Ed.open(pack);
            }''')
            page.locator('#vectorView').wait_for()
            assert vector_tab.is_hidden() and read_pixel(page, 2, 2) == [193, 49, 41, 255]
            page.locator('#layersTab').click()
            page.locator('#layerRasterize').click()
            assert page.locator('#layerRasterize').is_hidden() and page.locator('#vectorView').is_hidden()
            assert read_pixel(page, 2, 2) == [193, 49, 41, 255]
            texture(page, 'block/water_flow')
            assert canvas.evaluate('cv=>[cv.width,cv.height]') == [128, 128]
            assert vector_tab.is_hidden()
        page.locator('#edBack').click()

    page.evaluate('CB.go("settings")')
    page.locator('[data-settings="editor"]').click()
    page.locator('[data-k="size"] [data-v="128"]').click()
    assert page.evaluate('CB.D.set.size') == 128
    page.evaluate('CB.go("home")')
    page.locator('#homeNew').click()
    assert page.locator('#msize [data-v="128"]').get_attribute('aria-pressed') == 'true'
    page.locator('#mtype [data-v="skin"]').click()
    assert page.locator('#msize').is_hidden()
    page.locator('#mcreate').click()
    canvas.wait_for()
    assert canvas.evaluate('cv=>[cv.width,cv.height]') == [64, 64] and vector_tab.is_hidden()
    page.locator('#edBack').click()

    project('Vector studio', 128)
    scale = 8
    assert canvas.evaluate('cv=>[cv.width,cv.height]') == [128, 128]
    project_id = page.evaluate('CB.D.projects[0].id')

    def pixel(page, x=0, y=0):
        return read_pixel(page, int(x * scale), int(y * scale))

    def layers(texture_id='block/stone'):
        return page.evaluate('([id,tx])=>CB.find(id).textureLayers[tx].layers', [project_id, texture_id])

    def position(x, y):
        box = canvas.bounding_box()
        w, h = canvas.evaluate('cv=>[cv.width,cv.height]')
        return box['x'] + x * scale * box['width'] / w, box['y'] + y * scale * box['height'] / h

    def logical(point):
        return tuple(value / scale for value in point)

    def drag(start, end, release=True):
        page.mouse.move(*position(*start))
        page.mouse.down()
        page.mouse.move(*position(*end), steps=6)
        if release:
            page.mouse.up()

    def click(point):
        page.mouse.click(*position(*point))

    def tool(name):
        page.locator(f'[data-vector-tool="{name}"]').click()

    def action(name):
        page.locator(f'[data-vector-action="{name}"]').click()

    def depth(layer, value):
        field = page.locator(f'[data-layer-depth-value="{layer}"]')
        field.fill(value)
        field.press('Enter')

    def choose_color(slot, *colors):
        page.locator(f'[data-vector-color="{slot}"]').click()
        for color in colors:
            page.locator('#colorHex').fill(color)

    screen_color = '''([x,y,color])=>{
      const ink=document.querySelector('#vectorView'), texture=document.querySelector('#ec');
      if(ink.hidden)return false;
      const b=texture.getBoundingClientRect(), r=ink.getBoundingClientRect();
      const sx=Math.floor((b.left+x*b.width/texture.width-r.left)*ink.width/r.width);
      const sy=Math.floor((b.top+y*b.height/texture.height-r.top)*ink.height/r.height);
      return Array.from(ink.getContext('2d').getImageData(sx,sy,1,1).data).join()===color.join();
    }'''

    def wait_screen_color(x, y, color):
        page.wait_for_function(screen_color, arg=[x * scale, y * scale, color])

    def preview_pixels(face, points):
        return face.evaluate('''async (el,points)=>{
          const url=getComputedStyle(el).backgroundImage.slice(5,-2);
          const image=new Image();image.src=url;await image.decode();
          const canvas=document.createElement('canvas');canvas.width=image.width;canvas.height=image.height;
          const ctx=canvas.getContext('2d');ctx.drawImage(image,0,0);
          return points.map(([x,y])=>Array.from(ctx.getImageData(Math.floor(x*image.width/16),Math.floor(y*image.height/16),1,1).data));
        }''', points)

    base = pixel(page, 3, 3)
    edge_base = pixel(page, 2, 3)
    green = [122, 194, 74, 255]
    canvas_box = page.locator('#edArea').bounding_box()
    page.locator('#editTab').focus()
    page.keyboard.press('End')
    assert page.evaluate('document.activeElement.id') == 'vectorTab'
    page.keyboard.press('Enter')
    assert vector_tab.get_attribute('aria-selected') == 'true'
    assert page.locator('#edArea').bounding_box() == canvas_box
    assert page.locator('#canvasGrid').get_attribute('aria-pressed') == 'false'
    tool('rect')
    drag((2.25, 2.25), (7, 7))
    assert pixel(page, 3, 3) == green
    wait_screen_color(2.1, 3.5, edge_base)
    wait_screen_color(2.8, 3.5, green)
    assert pixel(page, 2, 3) != green, 'The native texture should stay at its export resolution'
    rectangle = layers()[-1]
    assert rectangle['vector']['kind'] == 'rect'
    for panel in ('edit', 'animation', 'layers', 'vector'):
        page.locator(f'#{panel}Tab').click()
        assert page.locator('#edArea').bounding_box() == canvas_box
        wait_screen_color(2.1, 3.5, edge_base)
        wait_screen_color(2.8, 3.5, green)

    page.locator('#previewTab').click()
    face = page.locator('#pvW .pv-face-front.vector-texture')
    face.wait_for()
    assert preview_pixels(face, [(2.1, 3.5), (2.8, 3.5)]) == [edge_base, green]
    page.locator('#textureTabs [data-id="block/stone"]').click()
    canvas.wait_for()

    drag((4, 4), (7, 6), release=False)
    wait_screen_color(3.5, 3.5, base)
    wait_screen_color(8.5, 7.5, green)
    assert pixel(page, 3, 3) == green
    assert layers()[-1] == rectangle, 'The in-progress drag rewrote the saved shape'
    page.keyboard.press('Escape')
    page.mouse.up()
    assert pixel(page, 3, 3) == green and layers()[-1] == rectangle
    drag((4, 4), (7, 6))
    drag((10, 9), (11.5, 9.5))
    assert pixel(page, 10, 8) == green
    rectangle = layers()[-1]['vector']

    choose_color('fill', '#D23B57', '#26ADDD')
    blue = [38, 173, 221, 255]
    wait_screen_color(6.5, 6.5, blue)
    assert pixel(page, 6, 6) == green
    assert layers()[-1]['vector']['fill'] == rectangle['fill']
    page.locator('#colorDone').click()
    assert layers()[-1]['vector']['fill'] == '#26adddff'
    page.keyboard.press('Control+z')
    assert pixel(page, 6, 6) == green and layers()[-1]['vector'] == rectangle
    page.keyboard.press('Control+Shift+z')
    assert pixel(page, 6, 6) == blue
    choose_color('stroke', '#4530E0')
    page.locator('#colorDone').click()
    page.locator('#vectorStrokeWidth').fill('1.5')
    page.locator('#vectorStrokeWidth').press('Enter')
    assert (layers()[-1]['vector']['stroke'], layers()[-1]['vector']['strokeWidth']) == ('#4530e0ff', 1.5)

    tool('pen')
    click((2, 12))
    drag((8, 10), (10, 10))
    click((14, 12))
    page.keyboard.press('Enter')
    curve = layers()[-1]['vector']
    assert curve['kind'] == 'path' and not curve['closed'] and len(curve['points']) == 3
    assert curve['tangents'][1]['smooth'] and curve['tangents'][1]['out'][0] > 1.8 * scale
    assert page.locator('[data-vector-tool="nodes"]').get_attribute('aria-pressed') == 'true'

    anchor = logical(curve['points'][1])
    click(anchor)
    outgoing = tuple(a + b for a, b in zip(anchor, logical(curve['tangents'][1]['out'])))
    drag(outgoing, (outgoing[0], outgoing[1] + 1.5))
    curve = layers()[-1]['vector']
    incoming, outgoing = (logical(curve['tangents'][1][side]) for side in ('in', 'out'))
    assert incoming[1] < -.8 and outgoing[1] > 1.3
    assert abs(incoming[0] * outgoing[1] - incoming[1] * outgoing[0]) < .005
    a, b = map(logical, curve['points'][:2])
    midpoint = tuple((4 * x + 4 * y + 3 * handle) / 8 for x, y, handle in zip(a, b, incoming))
    page.mouse.dblclick(*position(*midpoint))
    split = layers()[-1]['vector']
    assert len(split['points']) == 4 and sum(abs(x - y) for x, y in zip(logical(split['points'][1]), midpoint)) < .08
    page.keyboard.press('Control+z')
    assert layers()[-1]['vector'] == curve
    page.keyboard.press('Control+Shift+z')
    assert layers()[-1]['vector'] == split
    click(logical(split['points'][1]))
    action('corner')
    assert layers()[-1]['vector']['tangents'][1] == {'in': [0, 0], 'out': [0, 0], 'smooth': False}
    action('smooth')
    assert layers()[-1]['vector']['tangents'][1]['smooth']
    action('remove-anchor')
    assert len(layers()[-1]['vector']['points']) == 3
    action('toggle-path')
    assert layers()[-1]['vector']['closed']
    action('toggle-path')
    assert not layers()[-1]['vector']['closed']

    tool('pen')
    click((1, 1))
    drag((5, 2), (6, 3))
    click((1, 7))
    click((1, 1))
    assert layers()[-1]['vector']['closed'] and len(layers()[-1]['vector']['points']) == 3
    tool('ellipse')
    drag((11, 1), (15, 5))
    action('edit-path')
    ellipse = layers()[-1]['vector']
    assert ellipse['kind'] == 'path' and ellipse['closed'] and all(node['smooth'] for node in ellipse['tangents'])
    action('duplicate')
    assert [layer['vector'] for layer in layers()[-2:]] == [ellipse, ellipse]
    action('delete')
    action('rasterize')
    assert 'vector' not in layers()[-1]
    page.keyboard.press('Control+z')
    assert layers()[-1]['vector'] == ellipse
    assert page.locator('#vectorView').evaluate('c=>c.width>=Math.floor(c.getBoundingClientRect().width*2)')
    page.locator('#canvasCompare').click()
    split_control = page.locator('#compareSplit')
    split_control.wait_for()
    assert page.locator('#vectorView').evaluate('e=>getComputedStyle(e).clipPath.startsWith("inset(")')
    split_control.press('End')
    assert page.locator('#edWrap').evaluate('e=>parseFloat(e.style.getPropertyValue("--comparison-edge"))===e.querySelector("#ec").getBoundingClientRect().width')
    split_control.press('Home')
    wait_screen_color(6.5, 6.5, blue)
    page.keyboard.press('Escape')
    page.locator('#vectorView').wait_for()
    page.screenshot(path=str(artifacts / 'vectors-desktop.png'))

    png_color = pixel(page, 6, 6)
    with page.expect_download() as download:
        canvas.focus()
        page.keyboard.press('Control+Alt+e')
    assert download.value.suggested_filename == 'stone.png'
    assert download.value.path().read_bytes().startswith(b'\x89PNG\r\n\x1a\n')
    exported = page.evaluate('''async id=>{
      const zip=await ResourcePacks.buildZip(CB.find(id));
      const files=fflate.unzipSync(new Uint8Array(await zip.arrayBuffer()));
      const png=await createImageBitmap(new Blob([files['assets/minecraft/textures/block/stone.png']],{type:'image/png'}));
      const canvas=document.createElement('canvas');canvas.width=png.width;canvas.height=png.height;
      const ctx=canvas.getContext('2d');ctx.drawImage(png,0,0);png.close();
      return {size:[canvas.width,canvas.height],pixel:Array.from(ctx.getImageData(canvas.width*6/16,canvas.height*6/16,1,1).data)};
    }''', project_id)
    assert exported == {'size': [128, 128], 'pixel': png_color}

    pack_layers = layers()
    page.evaluate('''async id=>{
      const backup=await Workspace.buildBackup();
      const files=fflate.unzipSync(new Uint8Array(await backup.arrayBuffer()));
      const manifest=JSON.parse(new TextDecoder().decode(files['cubeon-workspace.json']));
      const p=manifest.state.projects.find(p=>p.id===id);
      p.textureLayers['block/stone'].layers.at(-1).vector.tangents[0].in=[1e6,0];
      files['cubeon-workspace.json']=new TextEncoder().encode(JSON.stringify(manifest));
      try {await Workspace.inspectBackup(await BenchArchive.write(files));}
      catch(error) {if(error.message.includes('invalid vector shape'))return;throw error;}
      throw Error('An invalid control handle passed backup validation');
    }''', project_id)
    restored = page.evaluate('''async()=>{
      const backup=await Workspace.inspectBackup(await Workspace.buildBackup());
      CB.D.set.size=64;
      await Workspace.restoreBackup(backup,true);
      const pack=CB.D.projects[0];
      return {layers:pack.textureLayers['block/stone'].layers,size:pack.size,defaultSize:CB.D.set.size};
    }''')
    assert restored == {'layers': pack_layers, 'size': 128, 'defaultSize': 128}
    assert page.evaluate('LocalStore.flush()')
    page.wait_for_function('navigator.serviceWorker.controller && document.querySelector("#connectionBadge").dataset.ready==="true"')
    context.set_offline(True)
    page.reload(wait_until='domcontentloaded')
    page.locator(f'#home-grid .pc[data-id="{project_id}"]').click()
    canvas.wait_for()
    page.locator('#vectorTab').click()
    assert layers() == pack_layers and pixel(page, 6, 6) == png_color
    context.set_offline(False)

    texture(page, 'block/water_still')
    initial_frame = pixel(page, 2, 2)
    canvas.focus()
    page.keyboard.press('PageDown')
    tool('rect')
    drag((1.25, 1.25), (5, 5))
    frame_shape = layers('block/water_still')[-1]['vector']
    assert frame_shape['clip'] == {'x': 0, 'y': 128, 'w': 128, 'h': 128}
    page.locator('#animationTab').click()
    animation = page.locator('#animPreview.vector-texture')
    animation.wait_for()
    assert animation.evaluate('''cv=>{
      const ctx=cv.getContext('2d'),sample=x=>ctx.getImageData(Math.floor(x*cv.width/16),Math.floor(2.5*cv.height/16),1,1).data.join();
      return sample(1.8)==='122,194,74,255'&&sample(1.1)!==sample(1.8);
    }''')
    page.locator('#animPlay').click()
    page.wait_for_function('document.querySelector("#edAnimation").dataset.playingFrame!=="1"')
    page.locator('#animPlay').click()
    animation.wait_for()
    page.locator('#previewTab').click()
    animated_face = page.locator('#pvW .pv-texture.vector-texture').first
    animated_face.wait_for()
    assert animated_face.evaluate('c=>c.width>128&&c.height>128')
    page.locator('#textureTabs [data-id="block/water_still"]').click()
    canvas.wait_for()
    page.locator('#vectorTab').click()
    page.keyboard.press('PageUp')
    assert page.locator('#vectorObjects button').count() == 0 and pixel(page, 2, 2) == initial_frame

    texture(page, 'block/bricks')
    page.locator('#layersTab').click()
    page.locator('#layerAdd').click()
    relief_layer = layers('block/bricks')[-1]['id']
    depth(relief_layer, '1.5')
    page.locator('#editTab').click()
    page.locator('#edHex').fill('#C13129')
    click((1.6875, 5.6875))
    page.locator('#edHex').fill('#26ADDD')
    click((1.9375, 5.6875))
    page.locator('#previewTab').click()
    block_cap = page.locator('#pvW .pv-face-top[data-relief-pixel]:has(> div)').first
    block_cap.wait_for()
    assert preview_pixels(block_cap, [(1.6875, 5.6875), (1.9375, 5.6875)]) == [[193, 49, 41, 255], blue]
    relief = page.evaluate('''async id=>{
      const zip=await ResourcePacks.buildZip(CB.find(id));
      const files=fflate.unzipSync(new Uint8Array(await zip.arrayBuffer()));
      const model=JSON.parse(new TextDecoder().decode(files['assets/minecraft/models/block/bricks.json']));
      const top=model.elements.find(element=>element.faces.up?.texture==='#cubeon_relief_bricks_0');
      const location=model.textures.cubeon_relief_bricks_0.replace(':','/textures/');
      const image=await createImageBitmap(new Blob([files['assets/'+location+'.png']],{type:'image/png'}));
      const cv=document.createElement('canvas');cv.width=image.width;cv.height=image.height;
      const ctx=cv.getContext('2d');ctx.drawImage(image,0,0);image.close();
      const pixels=[13,15].flatMap(x=>Array.from(ctx.getImageData(x,45,1,1).data));
      return {height:top.to[1],uv:top.faces.up.uv,size:[cv.width,cv.height],pixels};
    }''', project_id)
    assert relief == {'height': 17.5, 'uv': [1, 5, 2, 6], 'size': [128, 128], 'pixels': [193, 49, 41, 255, *blue]}
    page.screenshot(path=str(artifacts / 'high-res-block-relief.png'), scale='css')

    texture(page, 'block/grass_block_top')
    grass = page.locator('#textureTabs [data-id="block/grass_block_top"]')
    points = [(4.25, 6.2), (4.7, 6.2), (7, 6)]
    page.locator('#previewTab').click()
    grass_base = page.locator('#pvW .pv-face-top[data-texture-id="block/grass_block_top"]:not([data-relief-pixel])')
    grass_base.wait_for()
    original_grass = preview_pixels(grass_base, points)
    grass.click()
    canvas.wait_for()
    vector_tab.click()
    tool('pen')
    click((3, 4))
    drag((12, 5), (12, 6.5))
    click((7, 10))
    click((3, 4))
    choose_color('fill', '#7AC24A')
    page.locator('#colorDone').click()
    grass_layer = layers('block/grass_block_top')[-1]['id']
    page.locator('#layersTab').click()
    depth(grass_layer, '0.912')
    page.locator('#previewTab').click()
    grass_cap = page.locator(f'#pvW .pv-face-top[data-vector-relief="{grass_layer}"]')
    grass_cap.wait_for()
    assert preview_pixels(grass_base, points) == original_grass, 'The raised path is still painted on the grass below'
    assert preview_pixels(grass_cap, points) == [[0, 0, 0, 0], green, green], 'A raised path picked up grass from the logical grid'
    assert grass_cap.locator('div').evaluate('e=>getComputedStyle(e).clipPath.startsWith("path(")')
    assert abs(grass_cap.evaluate('e=>new DOMMatrix(getComputedStyle(e).transform).m42') + 85 + .912 * 170/16) < .001
    walls = page.locator(f'#pvW .pv-vector-wall[data-vector-relief="{grass_layer}"]')
    assert walls.evaluate_all('''items=>items.some(e=>{
      const m=new DOMMatrix(getComputedStyle(e).transform);
      return Math.abs(m.m11)>.1&&Math.abs(m.m13)>.1;
    })'''), 'The extrusion walls did not follow the diagonal path'
    exported = page.evaluate('''async ([id, layer]) => {
      const pack=CB.find(id);
      async function unpack(project) {
        const blob=await ResourcePacks.buildZip(project);
        const files=fflate.unzipSync(new Uint8Array(await blob.arrayBuffer()));
        const model=JSON.parse(new TextDecoder().decode(files['assets/minecraft/models/block/grass_block.json']));
        const top=await createImageBitmap(new Blob([files['assets/minecraft/textures/block/grass_block_top.png']],{type:'image/png'}));
        const canvas=Object.assign(document.createElement('canvas'),{width:top.width,height:top.height});
        const ctx=canvas.getContext('2d');ctx.drawImage(top,0,0);top.close();
        const data=ctx.getImageData(0,0,canvas.width,canvas.height).data;
        const gray=Array.from({length:data.length/4},(_,i)=>i*4).every(i=>data[i]===data[i+1]&&data[i]===data[i+2]);
        const elements=model.elements;
        const cap=elements.find(e=>e.faces.up?.texture.endsWith('_vector_'+layer));
        const walls=elements.filter(e=>Object.values(e.faces).some(f=>f.texture.includes('_wall_')));
        return {gray,height:cap?.to[1],walls:walls.length,diagonal:walls.some(e=>e.rotation&&e.rotation.axis==='y'),
          validUV:walls.every(e=>Object.values(e.faces).every(f=>f.uv.every(v=>v>=0&&v<=16)))};
      }
      return {current:await unpack(pack),legacy:await unpack({...pack,minecraftVersion:'1.21.1'})};
    }''', [project_id, grass_layer])
    assert exported['current'] == {'gray': True, 'height': 16.912, 'walls': walls.count(), 'diagonal': True, 'validUV': True}
    assert exported['legacy']['gray'] and not exported['legacy']['diagonal'], exported['legacy']
    page.screenshot(path=str(artifacts / 'vectors-grass-relief.png'), scale='css')
    page.locator(f'[data-layer-mirror="{grass_layer}"]').check()
    underside = page.locator(f'#pvW .pv-face-bottom[data-vector-relief="{grass_layer}"]')
    underside.wait_for()
    assert preview_pixels(underside, points) == [[0, 0, 0, 0], green, green]

    texture(page, 'item/diamond_sword')
    page.locator('#editTab').click()
    page.locator('#edHex').fill('#C13129')
    page.locator('#layersTab').click()
    page.locator('#layerAdd').click()
    pixel_layer = layers('item/diamond_sword')[-1]['id']

    depth(pixel_layer, '0.25')
    page.locator(f'[data-layer-mirror="{pixel_layer}"]').check()
    click((8.625, 7.625))
    page.locator('#vectorTab').click()
    tool('ellipse')
    drag((7.25, 6.25), (11.25, 9.25))
    action('edit-path')
    sword = page.locator('#textureTabs [data-id="item/diamond_sword"]')
    vector_layer = layers('item/diamond_sword')[-1]['id']

    page.locator('#previewTab').click()
    flat_cap = page.locator('#pvW .pv-face-front.vector-texture[data-relief-pixel]').first
    flat_cap.wait_for()
    assert preview_pixels(flat_cap, [(8, 8)]) == [green]
    sword.click()
    canvas.wait_for()
    page.locator('#layersTab').click()
    depth(vector_layer, '2.084')
    page.locator('#previewTab').click()
    raised = page.locator(f'#pvW .pv-face-front[data-vector-relief="{vector_layer}"]')
    raised.wait_for()
    assert raised.count() == 1
    assert preview_pixels(raised, [(7.1, 7.5), (7.9, 7.5)]) == [[0, 0, 0, 0], green]
    assert 8 < page.locator('#pvW .pv-vector-wall').count() < 100
    sword_base = page.locator('#pvW .pv-face-front:not([data-relief-pixel])').first
    assert preview_pixels(sword_base, [(8.625, 7.625)]) == [[193, 49, 41, 255]]
    page.screenshot(path=str(artifacts / 'vectors-item-relief.png'), scale='css')
    item_walls = page.locator(f'#pvW .pv-vector-wall[data-vector-relief="{vector_layer}"]')
    count = item_walls.count()
    sword_back = page.locator(f'#pvW .pv-face-back[data-vector-relief="{vector_layer}"]')
    def back_planes():
        return sword_back.evaluate_all('items=>items.map(e=>new DOMMatrix(getComputedStyle(e).transform).m43)')
    assert all(z > 0 for z in back_planes())
    page.locator(f'[data-layer-mirror="{vector_layer}"]').check()
    assert any(z < 0 for z in back_planes())
    assert item_walls.count() == 2 * count
    item = page.evaluate('''async ([id,layer])=>{
      const blob=await ResourcePacks.buildZip(CB.find(id));
      const files=fflate.unzipSync(new Uint8Array(await blob.arrayBuffer()));
      const model=JSON.parse(new TextDecoder().decode(files['assets/minecraft/models/item/diamond_sword.json']));
      function planes(direction) {
        return model.elements.filter(e=>e.faces[direction]?.texture.endsWith('_vector_'+layer)).map(e=>e.to[2]);
      }
      return [Math.max(...planes('south')),Math.min(...planes('north'))];
    }''', [project_id, vector_layer])
    assert all(abs(a - b) < .001 for a, b in zip(item, [10.834, 5.166])), item

    work = 'block/andesite'
    texture(page, work)
    layer_buttons = []
    for index, (position_at, color) in enumerate([((2.625, 2.625), '#C13129'), ((8.625, 8.625), '#FDBA29'), ((12.625, 12.625), '#26ADDD')]):
        page.locator('#layersTab').click()
        page.locator('#layerAdd').click()
        added = layers(work)[-1]['id']
        layer_buttons.append(added)
        if index != 1:
            depth(added, '0')
        page.locator('#editTab').click()
        page.locator('#edHex').fill(color)
        click(position_at)
    first, untouched, last = layer_buttons
    page.locator('#layersTab').click()
    page.locator(f'[data-layer-visibility="{untouched}"]').click()
    before = layers(work)
    page.locator(f'[data-layer-select="{last}"]').click()
    page.locator(f'[data-layer-select="{first}"]').click(modifiers=['Shift'])
    assert set(page.locator('[data-layer-select][aria-pressed="true"]').evaluate_all('items=>items.map(e=>e.dataset.layerSelect)')) == {first, last}
    assert page.locator('#layerJoin').inner_text() == 'Merge selected'
    page.locator('#layerJoin').click()
    merged = layers(work)
    assert len(merged) == 3 and merged[:2] == [before[0], before[2]]
    assert pixel(page, 2.625, 2.625) == [193, 49, 41, 255] and pixel(page, 12.625, 12.625) == blue
    page.keyboard.press('Control+z')
    assert layers(work) == before and page.locator('[data-layer-select][aria-pressed="true"]').count() == 2
    page.keyboard.press('Control+Shift+z')
    assert layers(work) == merged

    page.locator('#vectorTab').click()
    shapes = []
    for start, end in (((2, 2), (5, 5)), ((6, 6), (9, 9)), ((11, 10), (14, 14))):
        tool('rect')
        drag(start, end)
        shapes.append(layers(work)[-1]['id'])
    page.locator('#layersTab').click()
    depth(shapes[0], '.7')
    depth(shapes[2], '1.2')
    page.locator('#vectorTab').click()
    item = lambda shape: page.locator(f'[data-vector-object="{shape}"]')
    item(shapes[2]).click()
    page.keyboard.down('Shift')
    click((3.5, 3.5))
    page.keyboard.up('Shift')
    assert item(shapes[0]).get_attribute('aria-pressed') == 'true'
    item(shapes[1]).click(modifiers=['Shift'])
    item(shapes[1]).click(modifiers=['Shift'])
    assert item(shapes[1]).get_attribute('aria-pressed') == 'false'
    assert page.locator('#vectorStrokeWidth').is_disabled()
    before = layers(work)
    page.locator('#vectorJoin').click()
    joined = layers(work)
    membership = {layer['id']: layer['groupId'] for layer in joined if 'groupId' in layer}
    assert set(membership) == {shapes[0], shapes[2]} and len(set(membership.values())) == 1
    assert [{key: value for key, value in layer.items() if key != 'groupId'} for layer in joined] == before
    group_id = membership[shapes[0]]
    vector_group = page.locator(f'#vectorObjects [data-layer-group="{group_id}"]')
    assert vector_group.get_attribute('aria-expanded') == 'false' and item(shapes[0]).is_hidden()
    vector_group.click()
    assert item(shapes[0]).is_visible() and item(shapes[2]).is_visible()
    page.locator('#layersTab').click()
    assert page.locator(f'#textureLayers [data-layer-group="{group_id}"]').is_visible()
    page.keyboard.press('Control+z')
    assert layers(work) == before
    page.keyboard.press('Control+Shift+z')
    assert layers(work) == joined
    assert page.evaluate('''async ([id,tx])=>{
      const backup=await Workspace.inspectBackup(await Workspace.buildBackup());
      return backup.state.projects.find(item=>item.id===id).textureLayers[tx].layers;
    }''', [project_id, work]) == joined
    page.locator(f'#textureLayers [data-layer-ungroup="{group_id}"]').click()
    assert layers(work) == before
    print('PASS: Shift-click in Layers and on the vector canvas, selected-only merge, editable depth groups, Undo, and backup retention', flush=True)

    page.locator('#textureTabs [data-id="block/water_still"]').click()
    canvas.wait_for()
    page.locator('#vectorTab').click()

    page.set_viewport_size({'width': 390, 'height': 844})
    page.locator('#edR').tap()
    assert page.locator('#edVector').is_visible()
    assert page.locator('#edRight').evaluate('e=>e.scrollWidth===e.clientWidth')
    assert page.locator('[data-vector-color="fill"]').evaluate('''button=>{
      const bounds=button.getBoundingClientRect();
      return button.firstElementChild.getBoundingClientRect().width===18 &&
        button.lastElementChild.getBoundingClientRect().right<bounds.right;
    }''')
    page.screenshot(path=str(artifacts / 'vectors-mobile-sidebar.png'))
    page.locator('[data-vector-tool="pen"]').tap()
    assert page.locator('#edR').get_attribute('aria-expanded') == 'false'
    page.touchscreen.tap(*position(2, 2))
    page.touchscreen.tap(*position(8, 2))
    page.touchscreen.tap(*position(3, 8))
    page.touchscreen.tap(*position(2, 2))
    assert layers('block/water_still')[-1]['vector']['closed']
    assert not errors, errors
    context.close()
    print('PASS: Vector resolution gating, legacy shapes, live curves and colors, sharp canvas tabs, Compare, animation, high-resolution 3D relief, exports, offline recovery, and mobile tools', flush=True)
