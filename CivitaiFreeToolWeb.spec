# -*- mode: python ; coding: utf-8 -*-


from pathlib import Path
import runpy
native_dll = runpy.run_path(str(Path(SPECPATH)/'scripts'/'build_native.py'))['build'](SPECPATH)
extra_data = [(str(native_dll), 'native')] if native_dll else []
extra_data += runpy.run_path(str(Path(SPECPATH)/'scripts'/'bundle_ssl_data.py'))['collect_ssl_runtime_data']()
a = Analysis(
    ['main_web.py'],
    pathex=[],
    binaries=[],
    datas=[('web', 'web')] + extra_data,
    hiddenimports=['clr', 'pystray._win32', 'vision_api', 'ai_content', 'mcp_autostart', 'mcp_paths',
                   # 2.10.0 摊平批的两个新模块：example_media 是懒加载链的公共判据，
                   # modelspec_meta 只在收尾/体检里 import，静态分析历史上就漏过同类本地模块
                   # （vision_api、ai_content 都是这么进去的）。漏了的后果不是启动报错，
                   # 而是用户机器上「补帧/体检」那一档在打包产物里 ImportError。
                   'example_media', 'modelspec_meta', 'related_models', 'model_catalog',
                   'related_api', 'gallery_pipeline', 'gallery_remote', 'gallery_agent_store'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='CivitaiFreeToolWeb',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version='version_info.txt',
    icon=['icon.ico'],
)
