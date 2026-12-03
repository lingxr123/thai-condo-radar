"""生成单文件离线版地图（发到手机随时打开，不依赖任何服务器）。

把 vendor/leaflet.css、vendor/leaflet.js 内联进 index.html，数据本就内嵌，
底图走在线 OSM 瓦片（手机浏览器直连可用）。产出 out/thai-condo-radar-mobile.html，
通过微信/QQ 发到手机，浏览器打开即用。
"""
import os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, 'out')

html = open(os.path.join(OUT, 'index.html'), encoding='utf-8').read()
css = open(os.path.join(OUT, 'vendor', 'leaflet.css'), encoding='utf-8').read()
js = open(os.path.join(OUT, 'vendor', 'leaflet.js'), encoding='utf-8').read()

link_tag = '<link rel="stylesheet" href="vendor/leaflet.css">'
script_tag = '<script src="vendor/leaflet.js"></script>'
assert link_tag in html, 'leaflet.css 引用形式变化，检查 index.html'
assert script_tag in html, 'leaflet.js 引用形式变化，检查 index.html'
assert '</script>' not in js, 'leaflet.js 含 </script> 字面量，内联会截断'

html = html.replace(link_tag, '<style>\n' + css + '\n</style>')
html = html.replace(script_tag, '<script>\n' + js + '\n</script>')

dst = os.path.join(OUT, 'thai-condo-radar-mobile.html')
open(dst, 'w', encoding='utf-8').write(html)
print(f'单文件版: {dst}')
print(f'大小 {os.path.getsize(dst) / 1024:.0f} KB（原 {os.path.getsize(os.path.join(OUT, "index.html")) / 1024:.0f} KB）')
print('剩余 vendor 引用:', html.count('vendor/'))
