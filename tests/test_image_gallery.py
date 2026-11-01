import sys,unittest,json,base64,os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch,Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PIL import Image,PngImagePlugin
import image_gallery,webui

class GalleryTests(unittest.TestCase):
    def test_saved_civitai_meta_and_resources_retained(self):
        r=image_gallery.generation({'id':123,'width':1024,'height':1536,'meta':{'prompt':'landscape','steps':12},'resources':[{'name':'Landscape','modelId':7}]})
        self.assertEqual(r['meta']['steps'],12);self.assertEqual(r['resources'][0]['modelId'],7)
        self.assertEqual(r['image_page'],'https://civitai.com/images/123')
    def test_original_preview_reads_png_metadata_before_conversion(self):
        with TemporaryDirectory() as d:
            p=Path(d)/'original.png';png=PngImagePlugin.PngInfo();png.add_text('parameters','mountain landscape\nNegative prompt: blur\nSteps: 26, CFG scale: 6, Seed: 123')
            Image.new('RGB',(50,70),'blue').save(p,pnginfo=png)
            result=image_gallery.preview({'local_path':str(p)},{});self.assertEqual(result['meta']['prompt'],'mountain landscape');self.assertEqual(result['meta']['Steps'],'26')

    def test_nonfinite_model_metadata_serializes_as_valid_json_without_mutation(self):
        with TemporaryDirectory() as d:
            model=Path(d)/'anima测试 e20-styles.safetensors';model.write_bytes(b'fixture');info=model.with_suffix('.civitai.info');original=json.dumps({'name':'fixture','images':[{'url':'https://image.civitai.com/a/width=100/x.png','meta':{'cfgScale':float('nan'),'steps':float('inf')}}]});info.write_text(original,encoding='utf-8')
            api=webui.Api.__new__(webui.Api);api.cfg={};raw=api.get_model_detail(str(model));result=json.loads(raw,parse_constant=lambda _:self.fail('invalid nonfinite JSON'))
            self.assertTrue(result['ok']);self.assertIsNone(result['info']['images'][0]['meta']['cfgScale']);self.assertEqual(info.read_text(encoding='utf-8'),original)

    def test_online_generation_queries_exact_image_with_meta_and_caches(self):
        api=webui.Api.__new__(webui.Api);api.cfg={};api._gallery_item=Mock(return_value={'image_id':7,'meta':{},'resources':[]})
        with patch.object(webui.civitai_api,'CivitaiAPI') as client:
            client.return_value.get_image_metadata.return_value={'id':7,'meta':{'prompt':'safe landscape'},'resources':[{'name':'fixture resource'}]}
            first=api.get_gallery_metadata('fixture',0);second=api.get_gallery_metadata('fixture',0);self.assertEqual(first['meta']['prompt'],'safe landscape');self.assertTrue(second['online_metadata']);self.assertEqual(client.return_value.get_image_metadata.call_count,1)

    def test_image_metadata_api_uses_with_meta_and_checks_returned_id(self):
        import civitai_api
        client=civitai_api.CivitaiAPI();client._get=Mock(return_value={'items':[{'id':99,'meta':{'prompt':'wrong image'}}]})
        # browsingLevel=31 必须在参数里：官方过滤是 `browsingLevel ?? nsfw ?? publicBrowsingLevelsFlag`，
        # 不显式给就只放行 PG，非 PG 样图连图带提示词一起静默丢失（实测 Soft 图不带参数 items:[]）。
        self.assertEqual(client.get_image_metadata(7),{})
        client._get.assert_called_once_with('/images',params={'imageId':'7','withMeta':'true','limit':1,'browsingLevel':'31'},retries=1)
        with self.assertRaises(ValueError):client.get_image_metadata('bad/id')

    def test_image_metadata_browsing_level_can_be_narrowed(self):
        import civitai_api
        client=civitai_api.CivitaiAPI();client._get=Mock(return_value={'items':[]})
        client.get_image_metadata(7,browsing_level=1)
        self.assertEqual(client._get.call_args.kwargs['params']['browsingLevel'],'1')
        client.get_image_metadata(7,browsing_level=0)      # 非法档位：宁可不传也不编造
        self.assertNotIn('browsingLevel',client._get.call_args.kwargs['params'])

    def test_comfy_generation_reads_connected_sampler_and_not_unrelated_text(self):
        graph={'1':{'class_type':'KSampler','inputs':{'positive':['2',0],'negative':['3',0],'model':['4',0],'steps':20,'cfg':6,'seed':7}},'2':{'class_type':'CLIPTextEncode','inputs':{'text':'mountain landscape'}},'3':{'class_type':'CLIPTextEncode','inputs':{'text':'blur'}},'4':{'class_type':'CheckpointLoaderSimple','inputs':{'ckpt_name':'demo.safetensors'}},'5':{'class_type':'CLIPTextEncode','inputs':{'text':'unconnected not used'}}}
        result=image_gallery.generation(saved={'prompt':json.dumps(graph)})
        self.assertEqual(result['meta']['prompt'],'mountain landscape');self.assertEqual(result['meta']['negativePrompt'],'blur');self.assertEqual(result['meta']['steps'],20);self.assertEqual(result['resources'][0]['name'],'demo.safetensors');self.assertNotIn('unconnected',result['meta']['prompt'])

    def test_missing_data_not_invented(self):
        r=image_gallery.generation({});self.assertEqual(r['meta'],{});self.assertEqual(r['resources'],[])
    def test_png_parameters_parsed(self):
        with TemporaryDirectory() as d:
            p=Path(d)/'example.png';meta=PngImagePlugin.PngInfo();meta.add_text('parameters','a watercolor landscape\nNegative prompt: blur\nSteps: 20, Sampler: Euler, CFG scale: 7, Seed: 123, Size: 640x480')
            Image.new('RGB',(20,30),'blue').save(p,pnginfo=meta)
            r=image_gallery.generation({},str(p));self.assertEqual(r['meta']['prompt'],'a watercolor landscape');self.assertEqual(r['meta']['negativePrompt'],'blur');self.assertEqual(r['meta']['Seed'],'123')
    def test_comfy_workflow_stays_read_only(self):
        with TemporaryDirectory() as d:
            p=Path(d)/'example.png';meta=PngImagePlugin.PngInfo();meta.add_text('prompt','{"7":{"class_type":"CLIPTextEncode","inputs":{"text":"landscape"}}}');Image.new('RGB',(10,10)).save(p,pnginfo=meta)
            r=image_gallery.generation({},str(p));self.assertIn('comfyPrompt',r['meta']);self.assertNotIn('prompt',r['meta'])
    def test_original_url_only_official_cdn(self):
        self.assertEqual(image_gallery.original_url('https://image.civitai.com/uuid/width=450/test.jpeg'),'https://image.civitai.com/uuid/original=true/test.jpeg')
        for u in ['http://127.0.0.1/img','https://evil.example/img','https://image.civitai.com.evil.example/img','file:///C:/a.png']:
            with self.assertRaises(ValueError):image_gallery.original_url(u)
    def test_original_bytes_preserved_and_preview_does_not_write(self):
        with TemporaryDirectory() as d:
            p=Path(d)/'example.png';Image.new('RGB',(30,50),'blue').save(p)
            b= p.read_bytes();data,fmt,w,h,orig=image_gallery.read_bytes({'local_path':str(p)},{});self.assertEqual(data,b);self.assertEqual((w,h),(30,50));self.assertTrue(orig)
            r=image_gallery.preview({'local_path':str(p)},{});self.assertTrue(r['ok']);self.assertEqual(p.read_bytes(),b);self.assertEqual(len(list(Path(d).iterdir())),1)
    def test_cached_preview_explicitly_not_original(self):
        with TemporaryDirectory() as d:
            p=Path(d)/'example.png';Image.new('RGB',(10,10)).save(p);r=image_gallery.preview({'b64':base64.b64encode(p.read_bytes()).decode()},{});self.assertFalse(r['original_available'])
    def test_invalid_gallery_index_never_reads_arbitrary_path(self):
        api=webui.Api.__new__(webui.Api);api.get_model_detail=Mock(return_value=json.dumps({'ok':True,'covers':[{}]}))
        for index in (-1,1,True,'0'):
            with self.assertRaises(ValueError):api._gallery_item('fixture',index)
    def test_save_uses_explicit_dialog_and_exact_source_bytes(self):
        with TemporaryDirectory() as d:
            src=Path(d)/'src.png';out=Path(d)/'out.png';Image.new('RGB',(20,10)).save(src)
            api=webui.Api.__new__(webui.Api);api.cfg={};api._gallery_item=Mock(return_value={'local_path':str(src)})
            w=Mock();w.create_file_dialog.return_value=(str(out),)
            with patch.object(webui.webview,'windows',[w]):r=api.save_gallery_image('fixture.safetensors',0)
            self.assertTrue(r['ok']);self.assertEqual(out.read_bytes(),src.read_bytes());w.create_file_dialog.assert_called_once()
    def test_cancel_save_writes_nothing(self):
        with TemporaryDirectory() as d:
            src=Path(d)/'src.png';Image.new('RGB',(10,10)).save(src)
            api=webui.Api.__new__(webui.Api);api.cfg={};api._gallery_item=Mock(return_value={'local_path':str(src)});w=Mock();w.create_file_dialog.return_value=None
            with patch.object(webui.webview,'windows',[w]):r=api.save_gallery_image('fixture.safetensors',0)
            self.assertTrue(r['canceled']);self.assertEqual(len(list(Path(d).iterdir())),1)
    def test_single_rename_never_falls_back_to_all_models(self):
        with TemporaryDirectory() as d:
            p=Path(d)/'fixture.safetensors';p.write_bytes(b'fixture');info=Path(d)/'fixture.civitai.info';info.write_text(json.dumps({'name':'Fixture'}),encoding='utf-8')
            api=webui.Api.__new__(webui.Api);api.cfg={};api.dl=Mock();api.model_rows=[{'path':'unrelated.safetensors'}]
            target=str(Path(d)/'new.safetensors')
            with patch.object(webui.model_manager,'rename_to_civitai',return_value=(target,['renamed'])) as rename:
                preview=api.rename_detail_to_civitai(str(p),True);self.assertTrue(preview['ok']);api.dl.relocate.assert_not_called()
                result=api.rename_detail_to_civitai(str(p),False);self.assertTrue(result['ok']);api.dl.relocate.assert_called_once_with(str(p),target)
                self.assertEqual(rename.call_count,2);self.assertEqual(api.model_rows[0]['path'],'unrelated.safetensors')

class ClipboardDibTests(unittest.TestCase):
    def test_jpeg_converts_to_real_dib(self):
        import io,struct
        from PIL import Image
        data=io.BytesIO();Image.new('RGB',(7,9),'blue').save(data,format='JPEG')
        dib=image_gallery.clipboard_dib(data.getvalue());self.assertNotEqual(dib[:2],b'BM');self.assertEqual(struct.unpack('<Iii',dib[:12]),(40,7,9))
    def test_native_copy_uses_owned_window_handle(self):
        import types
        api=webui.Api.__new__(webui.Api)
        api.cfg={'cache_original_images':True}
        api._window_appearance_controller=types.SimpleNamespace(window=types.SimpleNamespace(native=types.SimpleNamespace(Handle=types.SimpleNamespace(ToInt64=lambda:123))))
        # 复制不能复用 get_gallery_image：那条已接显示档（C站 width=/quality= 转码，剥 EXIF 且 ≤1440px），
        # 剪贴板里就不该是一张降级图。这里把它钉成「被调用即失败」。
        api.get_gallery_image=Mock(side_effect=AssertionError('复制不应走显示档 get_gallery_image'))
        api._gallery_item=Mock(return_value={'type':'image','url':'https://image.civitai.com/a/b/original=true/x.png'})
        with patch.object(image_gallery,'preview',return_value={'ok':True,'b64':base64.b64encode(b'fixture image bytes').decode()}) as prev, \
             patch.object(image_gallery,'copy_clipboard_image',return_value=True) as copy:
            self.assertTrue(api.copy_gallery_image('fixture.model',0)['ok']);copy.assert_called_once_with(b'fixture image bytes',123)
            self.assertNotIn('max_width',(prev.call_args.kwargs or {}),'原图档请求不得带显示档宽度')
            self.assertNotIn('quality',(prev.call_args.kwargs or {}),'原图档请求不得带显示档质量')

    def test_invalid_or_oversized_input_rejected(self):
        with self.assertRaises(Exception):image_gallery.clipboard_dib(b'not an image')
        with self.assertRaises(ValueError):image_gallery.clipboard_dib(b'x'*(image_gallery.LIMIT+1))

class FrameWriteGuardTests(unittest.TestCase):
    """摊平后示例帧的落盘守卫：目标必须落在权重自己目录里，且文件名证明它就属于这个权重。

    历史事故记录在 image_gallery.is_reparse_path：`<名>.images` 被做成指向别处的 junction 时，
    realpath 的「同层」校验照样通过，写盘跑到模型目录之外。摊平（2026-10-29）后帧直接躺在窝里，
    等价攻击换成两种——**整个窝是 junction**、**帧目标文件自己是指向别处的链接**——都必须被
    同一条守卫挡住；而「名字像帧但主干不是它」这一类必须一并拒绝，否则归属又变回靠猜。"""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.nest = self.root / "checkpoints"
        self.nest.mkdir()
        self.model = self.nest / "a.safetensors"
        self.model.write_bytes(b"model")
        self.other = self.nest / "b.safetensors"
        self.other.write_bytes(b"model")

    def reason(self, target, kind=""):
        return image_gallery.frame_write_reason(str(self.model), str(target), kind)

    def make_junction(self, link, target):
        import subprocess
        if os.name != "nt":
            self.skipTest("仅 Windows 支持 junction 语义")
        proc = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                              capture_output=True, text=True)
        if proc.returncode != 0 or not os.path.exists(str(link)):
            self.skipTest("当前环境不允许创建 junction")

    def test_own_frame_in_nest_is_allowed(self):
        self.assertEqual(self.reason(self.nest / "a_image_01.jpg"), "")
        self.assertEqual(self.reason(self.nest / "a_video_02.mp4"), "")
        self.assertTrue(image_gallery.is_frame_write_target(str(self.model), str(self.nest / "a_image_03.webp")))

    def test_bare_foreign_and_trick_names_rejected(self):
        for name in ("image_01.jpg",                      # 裸名：归属不到任何权重（正是加前缀的理由）
                     "b_image_01.jpg",                    # 别的权重的帧
                     "xa_image_01.jpg",                   # 前缀碰巧包住 a
                     "a_image_1.jpg",                     # 序号必须两位起
                     "a_image_01.txt",                    # 帧名 + 侧车扩展名：另一个 bundle 的侧车
                     "a_image_01.safetensors",            # 摊平后帧名与权重名同目录，绝不许覆盖权重
                     "a_image_01.jpg.tmp"):                # .tmp 不是最终目标名
            self.assertNotEqual(self.reason(self.nest / name), "", name)
        # 两条最容易出事的拒绝必须给得出原因（UI 要能把「为什么不落盘」讲清楚）
        self.assertIn("权重", self.reason(self.nest / "a_image_01.safetensors"))
        self.assertIn("主干", self.reason(self.nest / "b_image_01.jpg"))

    def test_kind_mismatch_rejected(self):
        self.assertNotEqual(self.reason(self.nest / "a_image_01.mp4", "video"), "")
        self.assertNotEqual(self.reason(self.nest / "a_video_01.mp4", "image"), "")
        self.assertEqual(self.reason(self.nest / "a_image_01.jpg", "image"), "")

    def test_outside_the_weight_dir_rejected(self):
        # 历史形状目录不再是写入落点：写入侧永不该再往 `.images` 里放东西
        legacy = self.nest / "a.images"
        legacy.mkdir()
        self.assertNotEqual(self.reason(legacy / "a_image_01.jpg"), "")
        sub = self.nest / "sub"
        sub.mkdir()
        self.assertNotEqual(self.reason(sub / "a_image_01.jpg"), "")
        elsewhere = self.root / "a_image_01.jpg"
        self.assertNotEqual(self.reason(elsewhere), "")

    def test_junction_nest_rejected_even_though_islink_says_no(self):
        """整个窝是指向别处的 junction：realpath 两边一致，只有重解析点属性能看出来。"""
        real = self.root / "real"
        real.mkdir()
        (real / "a.safetensors").write_bytes(b"model")
        link = self.root / "link"
        self.make_junction(link, real)
        wrapped = link / "a.safetensors"
        self.assertFalse(os.path.islink(str(link)))          # 守卫前提：islink 认不出 junction
        self.assertTrue(image_gallery.is_reparse_path(str(link)))
        self.assertNotEqual(image_gallery.frame_write_reason(str(wrapped), str(link / "a_image_01.jpg")), "")

    def test_symlink_or_junction_target_rejected(self):
        external = self.root / "outside.jpg"
        external.write_bytes(b"victim")
        target = self.nest / "a_image_01.jpg"
        try:
            os.symlink(str(external), str(target), target_is_directory=False)
        except (OSError, NotImplementedError):
            self.skipTest("本机不允许创建符号链接")
        self.assertTrue(image_gallery.is_reparse_path(str(target)) or os.path.islink(str(target)))
        self.assertNotEqual(self.reason(target), "")

    def test_reparse_target_file_rejected_without_privilege(self):
        """同上判据的可跑版本：无符号链接权限的机器上用打桩把目标文件报成重解析点。

        帧目标文件自己是指向别处的链接时，realpath 的目录比对照样相等，只能靠这一条分支拦住，
        否则「写首帧」会把字节顺着链接送到模型目录之外（与历史 `.images` junction 事故同一形态）。"""
        target = self.nest / "a_image_01.jpg"
        target.write_bytes(b"placeholder")
        real = image_gallery.is_reparse_path
        with patch.object(image_gallery, "is_reparse_path",
                          lambda p: True if os.path.normcase(str(p)) == os.path.normcase(str(target)) else real(p)):
            self.assertNotEqual(self.reason(target), "")
        self.assertEqual(self.reason(self.nest / "a_image_02.jpg"), "")

    def test_missing_directories_are_rejected_not_created(self):
        gone = self.root / "nope" / "a_image_01.jpg"
        self.assertNotEqual(image_gallery.frame_write_reason(str(self.root / "absent.safetensors"), str(gone)), "")


if __name__=='__main__':unittest.main()
