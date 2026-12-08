# -*- coding: utf-8 -*-
"""图片加载性能改动回归网 —— webui 侧（视频判定/体积上限/补帧幂等/本地优先）。

钉住任务清单第 1、6、8 条及第 3、4、7、9 条的 webui 接线。全部临时目录 + Mock，
不触网、不写用户配置、不碰真实模型库；api_key 一律 fixture 假值。"""
import inspect,json,os,shutil,sys,tempfile,threading,time,unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PIL import Image
import config,example_media,image_gallery,webui


class FakeResp:
    """可控假响应：同时支持 r.read() 与 r.read(size)，这样 pre-fix(整读)与 post-fix(流式)都能喂。"""
    def __init__(self,data,headers=None):self.data=data;self.pos=0;self.headers=headers or {}
    def read(self,size=None):
        if size is None:
            piece=self.data[self.pos:];self.pos=len(self.data);return piece
        piece=self.data[self.pos:self.pos+size];self.pos+=len(piece);return piece
    def __enter__(self):return self
    def __exit__(self,*a):return False

def fake_opener(data,headers=None):
    opener=Mock();opener.open=Mock(return_value=FakeResp(data,headers));return opener

@contextmanager
def loose_appdir():
    """后台入盘线程会往 APP_DIR 补写字节，TemporaryDirectory 的严格清理因此偶发
    OSError WinError 145「目录不为空」（实测同一用例 40 遍红 3 遍，且与断言无关）。
    这里换成「删不干净也不报错」的目录：用例关心的是缓存内容，不是临时目录一定被回收。"""
    d=tempfile.mkdtemp()
    try:
        yield d
    finally:
        shutil.rmtree(d,ignore_errors=True)

MB=1024*1024
U0='https://image.civitai.com/a/h0/original=true/f0.png'
U1='https://image.civitai.com/a/h1/original=true/f1.png'
U2='https://image.civitai.com/a/h2/original=true/f2.png'
V1='https://image.civitai.com/a/h1/original=true/clip1.mp4'
V2='https://image.civitai.com/a/h2/original=true/clip2.mp4'
POSTER1='https://image.civitai.com/a/h1/original=true/poster1.jpeg'

def make_api(cfg=None):
    api=webui.Api.__new__(webui.Api)
    api.cfg={'images_dir_autofill':True} if cfg is None else cfg
    api._cover_cache={}
    return api

def jpeg(color='blue',size=(60,40)):
    import io
    out=io.BytesIO();Image.new('RGB',size,color).save(out,format='JPEG');return out.getvalue()

def textured_jpeg(size=(80,50)):
    """「有画面」的样本帧：纯色图在这条链路上是畸形输入（画布没解出画面时的产物），
    不能拿它当正常样本，否则测试会把 bug 本身钉成期望行为。"""
    import io
    im=Image.new('RGB',size)
    im.putdata([((x*3)%256,(y*5)%256,(x*y*2)%256) for y in range(size[1]) for x in range(size[0])])
    out=io.BytesIO();im.save(out,'JPEG');return out.getvalue()

def write_model(d,name='m',images=()):
    """temp 下的假模型 + .civitai.info（find_info_file 的真实查找顺序）。"""
    model=Path(d)/(name+'.safetensors');model.write_bytes(b'fake-model-bytes')
    (Path(d)/(name+'.civitai.info')).write_text(json.dumps({'name':name,'images':list(images)}),encoding='utf-8')
    return str(model)

def make_dir_link(link,target):
    """Windows 优先 junction（普通权限即可），否则 symlink；都创建不了返回 False（跳过该用例）。"""
    if os.name=='nt':
        try:
            import _winapi;_winapi.CreateJunction(target,link);return True
        except Exception:pass
    try:
        os.symlink(target,link,target_is_directory=True);return True
    except (OSError,SystemError):
        return False

class VideoEntryJudgementTests(unittest.TestCase):
    # 钉住第 1 条（webui 侧）：真实库 type 100% 缺失，只按 type 判会误把 mp4 当静帧
    def test_is_video_entry_matrix(self):
        f=webui._is_video_entry
        self.assertTrue(f({'url':V1,'width':1920,'height':1080}))                     # 无 type + .mp4 → 视频
        self.assertTrue(f({'type':'video','url':U0}))                                 # type 兜底
        self.assertTrue(f({'type':'video','url':U0,'imageUrl':POSTER1}))
        self.assertFalse(f({'type':'image','url':U0}))                                # type='image' → 静帧
        self.assertFalse(f({'url':U1}))
        self.assertTrue(f({'url':'https://cdn.example/V.MP4?token=abc#f'}))           # 大写尾缀 + query/fragment
        self.assertTrue(f({'url':'https://image.civitai.com/a/b/orig/clip.webm'}))
        self.assertTrue(f({'url':'https://x/c.mov'}));self.assertTrue(f({'url':'https://x/c.mkv'}));self.assertTrue(f({'url':'https://x/c.avi'}))
        self.assertTrue(f({'url':U0,'imageUrl':V2}))                                  # imageUrl 是 mp4 的情形
        self.assertFalse(f({'url':'https://x/img.jpeg?v=.mp4'}))                      # query 里的尾缀不算
        for junk in (None,'string',123,[],{}):
            self.assertFalse(f(junk))                                                 # 非 dict 不抛错

    def test_video_ext_tables_stay_in_sync(self):
        import reverse_parse
        # 尾缀表在两处（reverse_parse 判定 / image_gallery 显示档拒写），不同步就会出现
        # 「一边判视频、一边当静帧送去 PIL 解码」。webui 侧不再自己留一份。
        self.assertEqual(reverse_parse.VIDEO_URL_EXTS,image_gallery.VIDEO_SUFFIXES)
        self.assertFalse(hasattr(webui,'VIDEO_URL_EXTS'))
        self.assertFalse(hasattr(webui,'_video_url_ext'))
        self.assertEqual(webui._video_source_url({'url':'  https://x/a.mp4  '}),'https://x/a.mp4')
        self.assertEqual(webui._video_source_url(None),'');self.assertEqual(webui._video_source_url('x'),'')

    def test_gui_cover_path_never_picks_mp4(self):
        """gui.py:442 直接调 reverse_parse.pick_cover_url（不经 webui），必须在共享判定里一起修好。"""
        import reverse_parse
        self.assertEqual(reverse_parse.pick_cover_url([{'url':V1},{'url':U0}]),U0)      # 无 type 的 mp4 不占封面
        self.assertEqual(reverse_parse.pick_cover_url([{'url':V1}]),'')                 # 只剩视频且无 poster → 无封面
        self.assertEqual(reverse_parse.pick_cover_url([{'url':V1,'imageUrl':POSTER1}]),POSTER1)
        # webui 判定必须是同一份实现（否则两处会再次分叉）
        for entry in ({'url':V1},{'url':U0},{'type':'video','url':U0},{'url':POSTER1}):
            self.assertEqual(webui._is_video_entry(entry),reverse_parse.is_video_image_entry(entry))

    def test_pick_cover_url_never_returns_mp4_as_cover(self):
        self.assertEqual(webui._pick_cover_url([{'type':'video','url':V1},{'url':U0}]),U0)          # 静帧优先
        self.assertEqual(webui._pick_cover_url([{'url':V1,'imageUrl':POSTER1}]),POSTER1)            # 只剩视频 → poster
        self.assertEqual(webui._pick_cover_url([{'url':V1}]),'')                                    # 老 info 无 poster
        self.assertEqual(webui._pick_cover_url(['garbage',{'url':U0}]),U0)                          # 非 dict 不抛错
        self.assertEqual(webui._pick_cover_url(None),'')

class CapBytesTests(unittest.TestCase):
    # 钉住第 6 条（webui 侧）
    def test_default_caps(self):
        self.assertEqual(webui._image_cap_bytes(None),20*MB)
        self.assertEqual(webui._video_cap_bytes(None),100*MB)   # 主控刚从 512MB 改小，绝不测回旧值
        self.assertEqual(webui._video_cap_bytes({}),100*MB)
        self.assertEqual(webui._image_cap_bytes({}),20*MB)
        self.assertEqual(webui._image_cap_bytes({'image_max_mb':50}),50*MB)

    def test_dirty_values_fall_back_to_default(self):
        self.assertEqual(webui._image_cap_bytes({'image_max_mb':0}),20*MB)
        self.assertEqual(webui._image_cap_bytes({'image_max_mb':-7}),20*MB)
        self.assertEqual(webui._image_cap_bytes({'image_max_mb':'脏值'}),20*MB)
        self.assertEqual(webui._image_cap_bytes({'image_max_mb':None}),20*MB)
        self.assertEqual(webui._video_cap_bytes({'video_max_mb':0}),100*MB)
        self.assertEqual(webui._video_cap_bytes({'video_max_mb':'x'}),100*MB)

    def test_download_video_default_matches_video_cap(self):
        default=inspect.signature(webui._download_video).parameters['max_bytes'].default
        self.assertEqual(default,100*MB)   # 不留比设置更大的暗档

    def test_fetch_deadline_s(self):
        self.assertEqual(webui._fetch_deadline_s(None),120)
        self.assertEqual(webui._fetch_deadline_s({}),120)
        self.assertEqual(webui._fetch_deadline_s({'fetch_deadline_s':1}),5)      # 下限 5
        self.assertEqual(webui._fetch_deadline_s({'fetch_deadline_s':10**6}),3600)
        self.assertEqual(webui._fetch_deadline_s({'fetch_deadline_s':'abc'}),120)
        self.assertEqual(webui._fetch_deadline_s({'fetch_deadline_s':0}),120)

class FillDirWritableTests(unittest.TestCase):
    """落盘守卫的判据面。2.9.x 摊平后帧直接躺在窝里，旧守卫（`_fill_dir_writable`：目标必须是
    与模型同层的那层 `.images` 子目录）在窝里恒真，等价判据换成 `_fill_root_writable`（查目录本身）
    加逐项目的 `_is_reparse_path(dest)`。两条都要守住同一个事故：字节写到模型目录之外。"""

    def test_plain_and_existing_checks(self):
        # 老守卫仍被两个遗留调用点用着（set_model_cover 的封面目标目录），不跟着摊平一起删，所以这里继续钉。
        with TemporaryDirectory() as d:
            model=write_model(d)
            self.assertTrue(webui._fill_dir_writable(os.path.join(d,'m.images'),model))            # 首次补帧目录还不存在
            blocker=Path(d)/'blocker.images';blocker.write_bytes(b'not-a-dir')
            self.assertFalse(webui._fill_dir_writable(str(blocker),model))                          # 同名文件占位
            self.assertFalse(webui._fill_dir_writable(os.path.join(d,'elsewhere','m.images'),model))# 不在模型同层

    def test_symlink_or_junction_outside_is_rejected(self):
        # 历史事故：`<名>.images` 被做成指向别处的 junction，旧的「目标与模型同层」realpath 校验照样通过，
        # 补帧字节就写到模型目录之外去了。摊平后没有那层子目录，等价攻击是**窝目录自己**被换成链接。
        # 注意 Python 的 os.path.islink 对 Windows junction 恒为 False，拒绝靠的是 `_is_reparse_path` 这一支。
        # 夹具把真身放在**另一个** TemporaryDirectory（模型目录之外），与线上威胁模型一致。
        with TemporaryDirectory() as d,TemporaryDirectory() as out:
            external=Path(out)/'archive';external.mkdir();(external/'marker.txt').write_text('keep',encoding='utf-8')
            write_model(str(external),images=[{'url':U0}])                     # 权重真身在模型目录之外
            link=os.path.join(d,'nest')
            if not make_dir_link(link,str(external)):self.skipTest('本机无法创建符号链接/junction')
            model=os.path.join(link,'m.safetensors')                           # 经链接访问，文件确实"在"
            self.assertTrue(os.path.isfile(model))
            self.assertFalse(webui._fill_root_writable(os.path.dirname(model)))
            r=make_api()._start_images_autofill(model)
            self.assertFalse(r['started']);self.assertIn('已拒绝',r['reason'])
            self.assertEqual(sorted(p.name for p in external.iterdir()),['m.civitai.info','m.safetensors','marker.txt'])

    def test_frame_target_that_is_a_link_is_not_followed(self):
        # 目录守卫放行之后还剩一个洞：攻击者在摊平后的帧名（`<主干>_image_01.png`）上预置一根指向别处的
        # 链接。落点就在权重旁边、目录本身没问题，只能靠逐项的 `_is_reparse_path(dest)` 拦住。
        with TemporaryDirectory() as d,TemporaryDirectory() as out:
            external=Path(out)/'archive';external.mkdir();(external/'marker.txt').write_text('keep',encoding='utf-8')
            model=write_model(d,images=[{'url':U0}]); base=os.path.splitext(model)[0]
            dest=webui._frame_file(base,'image',1,'.png')
            self.assertEqual(os.path.dirname(dest),os.path.abspath(d),'帧落点必须就在权重所在目录')
            planted=False
            try:
                os.symlink(str(external/'payload.png'),dest);planted=True      # 首选：目标文件本身是软链
            except (OSError,SystemError):
                planted=make_dir_link(dest,str(external))                       # 普通权限下退化成同名 junction
            if not planted:self.skipTest('本机无法创建符号链接/junction')
            def write_somewhere(url,dst,**kw):Path(dst).write_bytes(b'img');return True
            with patch.object(webui,'_download_image_limited',Mock(side_effect=write_somewhere)) as dl,\
                 patch.object(webui.shutil,'disk_usage',return_value=Mock(free=10**12)):
                stats=webui._images_fill_run(model,[('image',U0,dest)],{})
            dl.assert_not_called();self.assertEqual(stats['downloaded'],0)
            self.assertEqual([p.name for p in external.iterdir()],['marker.txt'],'被拒时绝不能往链接指向的目录写')
            self.assertEqual(webui._fill_pending_targets([('image',U0,dest)]),[],'链接不算待办，别反复撞它')

    def test_legacy_images_junction_is_neither_read_nor_written(self):
        # 存量库里 `<主干>.images` 可能正是当年那起事故留下的 junction。写入侧不再产出这层目录，
        # 但读取侧（example_media.collect）必须继续不跟随它，否则别处的图片会被当成这个权重的帧。
        with TemporaryDirectory() as d,TemporaryDirectory() as out:
            external=Path(out)/'archive';external.mkdir()
            (external/'image_01.jpg').write_bytes(textured_jpeg())
            model=write_model(d,images=[{'url':U0}]); base=os.path.splitext(model)[0]
            if not make_dir_link(os.path.join(d,'m.images'),str(external)):self.skipTest('本机无法创建符号链接/junction')
            self.assertEqual(example_media.collect(model),[],'历史目录是重解析点时一律不跟随')
            def fake_img(url,dst,**kw):Path(dst).write_bytes(b'img');return True
            with patch.object(webui,'_download_image_limited',side_effect=fake_img),\
                 patch.object(webui.shutil,'disk_usage',return_value=Mock(free=10**12)):
                stats=webui._images_fill_run(model,[('image',U0,webui._frame_file(base,'image',1,'.png'))],{})
            self.assertEqual(stats['downloaded'],1,stats)
            self.assertEqual([p.name for p in external.iterdir()],['image_01.jpg'],'外部目录零写入')
            self.assertTrue(os.path.isfile(os.path.join(d,'m_image_01.png')),'新帧只能落在窝里')


class FillTargetsTests(unittest.TestCase):
    def test_naming_and_video_split(self):
        # 命名与落点是契约本体，所以这里写**字面文件名**而不是再调一次 frame_name：
        # 摊平后 `<主干>_image_NN.<ext>` / `<主干>_video_NN.<ext>` 必须就在权重所在目录（2.9.x 起没有
        # `<主干>.images/` 这一层），主干前缀是「一窝多版本」时的唯一归属判据。
        with TemporaryDirectory() as d:
            base=os.path.join(d,'m')
            images=[{'url':U0},{'url':V1,'imageUrl':POSTER1},{'url':'https://image.civitai.com/a/h3/original=true/f3.webp?token=x'}]
            t=webui._images_fill_targets(base,images)
            self.assertEqual(t,[('image',U0,os.path.join(d,'m_image_01.png')),
                                ('image',POSTER1,os.path.join(d,'m_image_02.jpg')),
                                ('video',V1,os.path.join(d,'m_video_02.mp4')),
                                ('image','https://image.civitai.com/a/h3/original=true/f3.webp?token=x',os.path.join(d,'m_image_03.webp'))])
            self.assertEqual({os.path.dirname(dest) for _,_,dest in t},
                             {os.path.dirname(os.path.abspath(base))},'全部与权重同窝，不建子目录')
            self.assertNotIn('video',[k for k,_,_ in webui._images_fill_targets(base,images,want_videos=False)])
            self.assertEqual(webui._images_fill_targets(base,[None,'x',{'url':None},{}]),[])  # 脏条目不抛错

    def test_quota_accounts_for_every_dropped_item(self):
        """配额拦下的条数必须进账：9 条全是视频的示例只落 3 条时，界面/任务行要能看到「6 条被配额挡了」。

        真机起因（模型 1431085，侧车 9/9 全 video）：老实现把 `_VIDEO_LIMIT_PER_MODEL=3` 写死且
        什么都不报，用户只能靠翻目录发现少了一半多。计数与清单同一趟循环算，别再写第二份。"""
        with TemporaryDirectory() as d:
            base=os.path.join(d,'m')
            images=[{'url':'https://image.civitai.com/a/h%d/original=true/c%d.mp4'%(i,i)} for i in range(1,10)]
            q={}
            t=webui._images_fill_targets(base,images,video_limit=3,image_limit=5,want_posters=False,quota=q)
            self.assertEqual(q['total'],9)
            self.assertEqual((q['videos'],q['kept_videos'],q['dropped_videos']),(9,3,6),q)
            self.assertEqual(len([x for x in t if x[0]=='video']),3)
            self.assertEqual(q['stills'],0,'全视频示例且关首帧时不该有静帧需求')

    def test_zero_video_limit_means_unlimited(self):
        """video_limit=0 是「不限」，不是「一条都不落」——两处的口径必须一致。"""
        with TemporaryDirectory() as d:
            base=os.path.join(d,'m')
            images=[{'url':'https://image.civitai.com/a/h%d/original=true/c%d.mp4'%(i,i)} for i in range(1,10)]
            q={}
            t=webui._images_fill_targets(base,images,video_limit=0,want_posters=False,quota=q)
            self.assertEqual(q['kept_videos'],9,q)
            self.assertEqual(q['dropped_videos'],0,q)
            self.assertEqual(len([x for x in t if x[0]=='video']),9)

    def test_mp4_without_type_never_stored_as_jpg(self):
        # 旧实现只按 type=='video' 判 → mp4 原片会被存成 image_XX.jpg，这是本次修复的核心回归点
        with TemporaryDirectory() as d:
            t=webui._images_fill_targets(os.path.join(d,'m'),[{'url':V1}],want_posters=False)
            self.assertEqual([k for k,_,_ in t],['video'])
            self.assertTrue(t[0][2].endswith('video_01.mp4'))
            self.assertFalse(any(dest.endswith('image_01.jpg') for _,_,dest in t))

    def test_poster_source_is_local_mp4_or_small_video_tier(self):
        # 首帧的两个源：本地已有原片就零网络直接取；没有就另取一条 width=460 的**小视频档**出帧后即删。
        # 绝不允许 kind='image' 拿 mp4 直链（那是"把视频当静帧下载"的老病灶），也不许让首帧等整条原片
        #（实测一条原片 8.9~19MB、小档 2.3MB；真实库 108 个模型里 19 个示例图全是视频，
        #  等原片就等于界面长时间停在「正在补齐示例图 0/N」）。
        # want_posters 默认跟 video_thumb.available() 走，测试必须显式给定：同一行断言在带 native
        # DLL 的机器上与不带它的机器上会得出不同结论（门禁曾因此在 Windows 上转红）。
        with TemporaryDirectory() as d:
            base=os.path.join(d,'m');poster=os.path.join(d,'m_image_01.jpg')   # 摊平：首帧就在权重旁边
            tier='https://image.civitai.com/a/h1/width=%d/clip1.mp4'%webui._POSTER_VIDEO_TIER_W
            t=webui._images_fill_targets(base,[{'url':V1}],want_posters=True)
            self.assertEqual([k for k,_,_ in t],['video','poster'])
            self.assertEqual(t[1][1],tier,'本地没有原片时首帧取小视频档，不等整片')
            self.assertEqual(t[1][2],poster)
            self.assertFalse(any(k=='image' and u==V1 for k,u,_ in t))
            self.assertEqual([(k,s) for k,s,_ in webui._images_fill_targets(
                base,[{'url':V1}],want_videos=False,want_posters=True)],[('poster',tier)],
                '首帧不依赖本次是否落原片')
            # 原片已在盘上（新形状 `<主干>_video_01.mp4`）→ 零网络，直接拿它取帧
            new_video=webui._local_video_file(base,1,'.mp4')
            self.assertEqual(new_video,os.path.join(d,'m_video_01.mp4'))
            Path(new_video).write_bytes(b'f'*4096)
            self.assertEqual([(k,s) for k,s,_ in webui._images_fill_targets(
                base,[{'url':V1}],want_videos=False,want_posters=True)],
                [('poster',new_video)],'原片已在盘上就用本地文件，零网络')
        # 存量不搬家仍可用：历史形状（`<主干>.images/video_01.mp4`）里的原片也必须被认出来，
        # 否则老模型的每一条视频都要为「本地明明有片」再白跑一趟小视频档。
        with TemporaryDirectory() as d:
            base=os.path.join(d,'m')
            legacy=os.path.join(base+'.images','video_01.mp4')
            Path(legacy).parent.mkdir();Path(legacy).write_bytes(b'f'*4096)
            self.assertEqual([(k,s) for k,s,_ in webui._images_fill_targets(
                base,[{'url':V1}],want_videos=False,want_posters=True)],
                [('poster',legacy)],'历史子目录里的原片仍要作为零网络的取帧来源')

    def test_imageurl_pointing_at_mp4_is_never_a_picture_target(self):
        """info 里 imageUrl 也指 .mp4 的条目：它不是首帧静图。

        以前 poster 非空就直接排 ('image', mp4, image_XX.jpg)：PIL 校验必然失败、字节已经花掉，
        而且 poster 非空让「没有首帧才去取帧」那条分支永远进不去——这一帧就此永久空白。"""
        with TemporaryDirectory() as d:
            base=os.path.join(d,'m')
            t=webui._images_fill_targets(base,[{'url':V1,'imageUrl':V2}],want_posters=True)
            self.assertFalse([x for x in t if x[0]=='image'],t)
            self.assertEqual([k for k,_,_ in t],['video','poster'],t)
            self.assertTrue(t[1][1].endswith('.mp4') and 'width=' in t[1][1],
                            '要走小视频档取帧，而不是把 mp4 当图片下')

    def test_pending_order_puts_pictures_before_videos(self):
        # 画面先落盘、整片最后补：按 info 顺序排会让第一条 19MB 原片挡在所有人的首帧前面。
        with TemporaryDirectory() as d:
            base=os.path.join(d,'m')
            t=webui._images_fill_targets(base,[{'url':U0},{'url':V1},{'url':V2}],want_posters=True)
            pending=webui._fill_pending_targets(t)
            self.assertEqual([k for k,_,_ in pending],['image','poster','poster','video','video'],pending)
            self.assertEqual([u for k,u,_ in pending if k=='poster'],
                             [webui._civitai_thumb_url(V1,webui._POSTER_VIDEO_TIER_W),
                              webui._civitai_thumb_url(V2,webui._POSTER_VIDEO_TIER_W)])

    def test_pending_targets_size_rules(self):
        with TemporaryDirectory() as d:
            img_ok=Path(d)/'image_01.jpg';img_ok.write_bytes(b'x'*50)
            img_zero=Path(d)/'image_02.jpg';img_zero.write_bytes(b'')
            vid_small=Path(d)/'video_03.mp4';vid_small.write_bytes(b'x'*500)      # <=1KB 视为截断，重下
            vid_ok=Path(d)/'video_04.mp4';vid_ok.write_bytes(b'x'*2048)
            targets=[('image',U0,str(img_ok)),('image',U1,str(img_zero)),('video',V1,str(vid_small)),('video',V2,str(vid_ok))]
            pending=webui._fill_pending_targets(targets)
            self.assertEqual([(k,u) for k,u,_ in pending],[('image',U1),('video',V1)])

    def test_pending_requeues_solid_color_poster_exactly_once(self):
        # 旧版抓帧回传把画布没解出画面时的纯黑图写成了 image_XX.jpg，补帧随后按「已有首帧」跳过它，
        # 用户看到的「首帧空白」因此永远修不好。纯色必须当成缺口重取——但一个进程只重取一次：
        # 首帧本来就是黑场的视频（淡入开场）不该每次打开详情都重下一条约 1.6MB 的参考片。
        webui._flat_poster_needs_repair.repair_seen.clear()
        with TemporaryDirectory() as d:
            bad=Path(d)/'image_01.jpg';bad.write_bytes(jpeg())
            t=[('poster',V1,str(bad))]
            self.assertEqual([k for k,_,_ in webui._fill_pending_targets(t)],['poster'],'纯色首帧要重取')
            self.assertEqual(webui._fill_pending_targets(t),[],'同一个 dest 一个进程只重取一次')
            good=Path(d)/'image_02.jpg';good.write_bytes(textured_jpeg())
            self.assertEqual(webui._fill_pending_targets([('poster',V1,str(good))]),[],
                             '有画面的首帧不许被覆盖重取')
            junk=Path(d)/'image_03.jpg';junk.write_bytes(b'not-an-image')
            self.assertEqual(webui._fill_pending_targets([('poster',V1,str(junk))]),[],
                             '读不出内容的文件不判纯色（宁可跳过，别把补帧拖进反复重取）')
        webui._flat_poster_needs_repair.repair_seen.clear()

class FillRunTests(unittest.TestCase):
    def test_downloads_and_state(self):
        with TemporaryDirectory() as d:
            images=[{'url':U0},{'url':V1,'imageUrl':POSTER1}]
            model=write_model(d,images=images)
            def fake_img(url,dest,**kw):Path(dest).write_bytes(b'img');return True
            def fake_vid(url,dest,**kw):Path(dest).write_bytes(b'v'*2048);return True
            state={}
            targets=webui._images_fill_targets(os.path.splitext(model)[0],images)
            with patch.object(webui,'_download_image_limited',side_effect=fake_img),patch.object(webui,'_download_video',side_effect=fake_vid),\
                 patch.object(webui.shutil,'disk_usage',return_value=Mock(free=10**12)):
                stats=webui._images_fill_run(model,targets,{'image_max_mb':20,'video_max_mb':100},state=state)
            self.assertEqual((stats['downloaded'],stats['failed'],stats['skipped']),(3,0,0))
            # 摊平后帧就在窝里、名字带主干前缀；`.images` 那一层不许再被建出来
            for name in ('m_image_01.png','m_image_02.jpg','m_video_02.mp4'):
                self.assertTrue(os.path.isfile(os.path.join(d,name)),name)
            self.assertFalse(os.path.exists(os.path.join(d,'m.images')),'写入侧不得再产出 <主干>.images/')
            self.assertEqual(state['done'],3)
            # 幂等：全部已落盘 -> pending 为空，再跑零下载
            pending=webui._fill_pending_targets(targets)
            self.assertEqual(pending,[])

    def test_cancel_stops_remaining(self):
        with TemporaryDirectory() as d:
            model=write_model(d)
            cancel=threading.Event();cancel.set()
            with patch.object(webui,'_download_image_limited',Mock()) as dl:
                stats=webui._images_fill_run(model,[('image',U0,webui._frame_file(os.path.splitext(model)[0],'image',1,'.png'))],{},state=None,cancel=cancel)
            self.assertEqual(stats['downloaded'],0);self.assertIn('已取消',stats['msg']);dl.assert_not_called()

    def test_total_deadline_stops_remaining(self):
        with TemporaryDirectory() as d:
            model=write_model(d)
            with patch.object(webui,'_download_image_limited',Mock()) as dl:
                stats=webui._images_fill_run(model,[('image',U0,webui._frame_file(os.path.splitext(model)[0],'image',1,'.png'))],{},deadline_s=0)
            self.assertIn('超出总时限',stats['msg']);dl.assert_not_called()

    def test_poster_skipped_when_its_video_never_landed(self):
        # 首帧依赖原片：_download_video 走 .tmp + 原子替换，失败即不留文件。这时 poster 记「跳过」，
        # 绝不能再记一次「失败」——一次下载故障被计成两个坏消息，界面还会把它说成"本机取不到首帧"。
        with TemporaryDirectory() as d:
            model=write_model(d); base=os.path.splitext(model)[0]
            mp4=webui._local_video_file(base,1,'.mp4')
            targets=[('video',V1,mp4),('poster',mp4,webui._frame_file(base,'image',1,'.jpg'))]
            self.assertEqual(os.path.dirname(mp4),os.path.dirname(targets[1][2]),'原片与首帧必须同窝')
            with patch.object(webui,'_download_video',return_value=False) as dv,\
                 patch('video_thumb.first_frame',return_value=False) as ff,\
                 patch.object(webui.shutil,'disk_usage',return_value=Mock(free=10**12)):
                stats=webui._images_fill_run(model,targets,{'video_max_mb':100})
            self.assertEqual((stats['downloaded'],stats['failed'],stats['skipped']),(0,1,1),stats)
            dv.assert_called_once(); ff.assert_not_called()
            self.assertIn('视频原片没落成',stats['msg'],stats['msg'])

    def test_partial_run_does_not_hide_failures(self):
        # 有帧成、有帧没成：只报「补帧完成」等于把没落成的瞒下来，界面得能把坏消息说全。
        with TemporaryDirectory() as d:
            model=write_model(d); base=os.path.splitext(model)[0]
            targets=[('image',U0,webui._frame_file(base,'image',1,'.png')),
                     ('image',U1,webui._frame_file(base,'image',2,'.png'))]
            def half(url,dest,**kw):
                Path(dest).write_bytes(b'img');return url==U0
            with patch.object(webui,'_download_image_limited',side_effect=half),\
                 patch.object(webui.shutil,'disk_usage',return_value=Mock(free=10**12)):
                stats=webui._images_fill_run(model,targets,{})
            self.assertEqual((stats['downloaded'],stats['failed']),(1,1),stats)
            self.assertIn('1 帧失败',stats['msg'],stats['msg'])

    def test_oversized_original_falls_back_to_display_tier(self):
        # 真实库存在 22MB 的 PNG 原图（默认单张上限 20MB）：原图被拦不代表这帧没救，
        # 同一张的 width=1440 显示档只有几百 KB。以前只记「补帧失败」，而详情里明明看得见示例图。
        with TemporaryDirectory() as d:
            model=write_model(d,images=[{'url':U0,'width':4416,'height':3776}])
            dest=webui._frame_file(os.path.splitext(model)[0],'image',1,'.png')
            calls=[]
            def fake(url,dst,**kw):
                calls.append(url)
                if 'original=true' in url:
                    kw['meta'].update(reason='too_large',size=23*MB,limit=20*MB)
                    return False
                Path(dst).write_bytes(b'img');kw['meta'].update(reason='')
                return True
            with patch.object(webui,'_download_image_limited',side_effect=fake),\
                 patch.object(webui.shutil,'disk_usage',return_value=Mock(free=10**12)):
                stats=webui._images_fill_run(model,[('image',U0,dest)],{'image_max_mb':20})
            self.assertEqual((stats['downloaded'],stats['failed'],stats['downscaled']),(1,0,1),stats)
            self.assertEqual(len(calls),2,calls)
            self.assertIn('original=true',calls[0])
            self.assertIn('width=1440',calls[1]);self.assertNotIn('original=true',calls[1])
            self.assertIn('显示档',stats['msg'],stats['msg'])

    def test_failed_tier_fallback_surfaces_reason(self):
        # 降档也失败时，界面必须说出真实原因（原图超限），而不是只剩一句「补帧失败 N 帧」。
        with TemporaryDirectory() as d:
            model=write_model(d)
            dest=webui._frame_file(os.path.splitext(model)[0],'image',1,'.png')
            def fake(url,dst,**kw):
                kw['meta'].update(reason='too_large',size=23*MB,limit=20*MB)
                return False
            with patch.object(webui,'_download_image_limited',side_effect=fake),\
                 patch.object(webui.shutil,'disk_usage',return_value=Mock(free=10**12)):
                stats=webui._images_fill_run(model,[('image',U0,dest)],{'image_max_mb':20})
            self.assertEqual((stats['downloaded'],stats['failed']),(0,1),stats)
            self.assertIn('显示档',stats['msg'],stats['msg'])

    def test_free_space_math_and_skip(self):
        with patch.object(webui.shutil,'disk_usage',return_value=Mock(free=60*MB)):
            ok,_note=webui._fill_free_space_ok('X:/',{},'image');self.assertTrue(ok)          # 20+32=52MB < 60MB
            ok,note=webui._fill_free_space_ok('X:/',{},'video');self.assertFalse(ok)          # 100+32=132MB > 60MB
            self.assertIn('磁盘剩余',note);self.assertIn('已跳过',note)                          # msg 写明原因
        with patch.object(webui.shutil,'disk_usage',side_effect=OSError):
            ok,note=webui._fill_free_space_ok('X:/',{},'image');self.assertFalse(ok);self.assertIn('跳过',note)
        with TemporaryDirectory() as d:
            model=write_model(d)
            dest=example_media.frame_path(model,'image',1,'.png')          # 清单一律按新的落点口径构造
            self.assertEqual(dest,os.path.join(d,'m_image_01.png'))
            with patch.object(webui.shutil,'disk_usage',return_value=Mock(free=1024)),patch.object(webui,'_download_image_limited',Mock()) as dl:
                stats=webui._images_fill_run(model,[('image',U0,dest)],{})
            self.assertEqual((stats['skipped'],stats['downloaded']),(1,0));self.assertIn('磁盘剩余',stats['msg']);dl.assert_not_called()

    def test_junction_out_dir_rejected_with_zero_external_writes(self):
        # 遗留形状的一条：搬家工具/老版本残留可能把 `<主干>.images` 做成 junction，清单里仍可能出现
        # 指向它的旧落点。摊平后的目录守卫查的是**目标目录本身**，所以这种旧路径同样被拒。
        with TemporaryDirectory() as d,TemporaryDirectory() as out:
            model=write_model(d)
            external=Path(out)/'archive';external.mkdir()
            if not make_dir_link(os.path.join(d,'m.images'),str(external)):self.skipTest('本机无法创建符号链接/junction')
            with patch.object(webui,'_download_image_limited',Mock()) as dl:
                stats=webui._images_fill_run(model,[('image',U0,os.path.join(d,'m.images','image_01.png'))],{})
            self.assertEqual(stats['downloaded'],0);self.assertIn('已跳过',stats['msg'])
            self.assertEqual(list(external.iterdir()),[]);dl.assert_not_called()
            # 新形状的等价攻击（窝目录本身是 junction）见 FillDirWritableTests.test_symlink_or_junction_outside_is_rejected

    def test_link_at_dest_is_skipped_not_failed(self):
        """跳过和失败是两本账：一项被挡不该同时算成两条坏消息。

        旧实现在这里 skipped+1 之后又落到循环尾的 failed+1，于是「失败 N 帧」把用户引向
        一个根本不存在的网络问题，而真正的跳过原因（落点是链接）一个字都没露出来。"""
        with TemporaryDirectory() as d:
            model=write_model(d);base=os.path.splitext(model)[0]
            dest=webui._frame_file(base,'image',1,'.png')
            def only_dest(p):return os.path.normcase(os.path.abspath(str(p)))==os.path.normcase(dest)
            with patch.object(webui,'_is_reparse_path',side_effect=only_dest),\
                 patch.object(webui,'_download_image_limited',Mock()) as dl:
                stats=webui._images_fill_run(model,[('image',U0,dest)],{})
            self.assertEqual((stats['downloaded'],stats['skipped'],stats['failed']),(0,1,0),stats)
            dl.assert_not_called()
            self.assertTrue(stats['msg'],'跳过原因必须写出来，界面不能停在「补帧完成」')
            self.assertNotIn('完成',stats['msg'])

    def test_free_space_skip_is_skipped_not_failed(self):
        with TemporaryDirectory() as d:
            model=write_model(d);base=os.path.splitext(model)[0]
            dest=webui._frame_file(base,'image',1,'.png')
            with patch.object(webui.shutil,'disk_usage',return_value=Mock(free=1024)),\
                 patch.object(webui,'_download_image_limited',Mock()) as dl:
                stats=webui._images_fill_run(model,[('image',U0,dest)],{})
            self.assertEqual((stats['downloaded'],stats['skipped'],stats['failed']),(0,1,0),stats)
            dl.assert_not_called()
            self.assertTrue(stats['msg'],stats)


class AutofillGateTests(unittest.TestCase):
    def test_switch_off_never_starts_thread(self):
        api=make_api({'images_dir_autofill':False})
        with patch.object(webui.threading,'Thread',side_effect=AssertionError('开关关闭不得起线程')):
            r=api._start_images_autofill('anything')
        self.assertFalse(r['started']);self.assertIn('关闭',r['reason'])

    def test_preconditions(self):
        api=make_api()
        r=api._start_images_autofill('Z:/nope/such.model');self.assertFalse(r['started']);self.assertIn('不存在',r['reason'])
        with TemporaryDirectory() as d:
            model=write_model(d,images=[])
            r=api._start_images_autofill(model);self.assertFalse(r['started']);self.assertIn('没有示例图',r['reason'])
            api._storage_migrating=True
            r=api._start_images_autofill(model);self.assertIn('迁移',r['reason'])
            api._storage_migrating=False
            # 本地已齐 → 不起线程（幂等：重复打开详情零成本）。摊平后「已齐」按窝里的
            # `<主干>_image_NN.*` 判；历史 `.images/` 里的帧由读取端负责看见（example_media.collect，
            # 见 CoversMultiTests），补帧这一侧只按当前落点口径决定是否再跑。
            model2=write_model(d,name='m2',images=[{'url':U0}])
            (Path(d)/'m2_image_01.png').write_bytes(b'x'*40)
            self.assertFalse(os.path.isdir(os.path.join(d,'m2.images')))
            with patch.object(webui.threading,'Thread',side_effect=AssertionError('本地已齐不得起线程')):
                r=api._start_images_autofill(model2)
            self.assertFalse(r['started']);self.assertIn('已齐全',r['reason'])

    def test_single_task_gate_and_registry(self):
        api=make_api()
        with TemporaryDirectory() as d:
            m1=write_model(d,'a',[{'url':U0}]);m2=write_model(d,'b',[{'url':U1}])
            thread=Mock();thread.start=Mock()
            with patch.object(webui.threading,'Thread',return_value=thread),patch.object(webui,'_images_fill_run',return_value={'msg':'补帧完成','downloaded':1,'failed':0,'skipped':0}):
                r1=api._start_images_autofill(m1);r2=api._start_images_autofill(m2);r3=api._start_images_autofill(m1)
                self.assertTrue(r1['started']);self.assertEqual(thread.start.call_count,1)
                self.assertFalse(r2['started']);self.assertIn('已有补帧任务在跑',r2['reason'])   # 全局同时只 1 个
                self.assertTrue(r2['queued'],'闸门被占时后面的模型要排进队尾，不能一句「稍后再说」就丢掉')
                self.assertFalse(r3['started'])
                reg=api._autofill_registry();key=os.path.normcase(os.path.abspath(m1))
                self.assertEqual(reg['current'],key)
                self.assertEqual(reg['wait'],[(os.path.abspath(m2), True)])   # 同模型重复请求不占两个坑
                # current 释放但同模型任务未结束 → 拒绝重复起
                reg['current']=''
                r4=api._start_images_autofill(m1);self.assertFalse(r4['started']);self.assertIn('已在进行',r4['reason'])
                # worker 收尾：finished + 闸门自动交给排队里的下一个模型（批量下载不能只补第一个）
                job=reg['jobs'][key]
                api._images_autofill_worker(key,job,[('image',U0,webui._frame_file(os.path.join(d,'a'),'image',1,'.png'))])
                self.assertTrue(job['finished'])
                key2=os.path.normcase(os.path.abspath(m2))
                self.assertEqual(reg['current'],key2,'前一个跑完必须接手队尾那个')
                self.assertEqual(reg['wait'],[])
                self.assertEqual(thread.start.call_count,2)
                st=json.loads(api.get_images_autofill_state(m1))
                self.assertFalse(st['running']);self.assertEqual(st['msg'],'补帧完成')   # 状态可查、任务已收尾
                # 队尾也收尾后，闸门才允许第三次起
                api._images_autofill_worker(key2,reg['jobs'][key2],[('image',U1,webui._frame_file(os.path.join(d,'b'),'image',1,'.png'))])
                r5=api._start_images_autofill(m1)
                self.assertTrue(r5['started']);self.assertEqual(thread.start.call_count,3)     # 任务结束后闸门释放

    def test_state_and_cancel_rpc(self):
        api=make_api()
        with TemporaryDirectory() as d:
            m1=write_model(d,'a',[{'url':U0}])
            with patch.object(webui.threading,'Thread',return_value=Mock()):
                api._start_images_autofill(m1)
            reg=api._autofill_registry();key=os.path.normcase(os.path.abspath(m1))
            st=json.loads(api.get_images_autofill_state())        # 不带 path -> 当前任务
            self.assertTrue(st['running']);self.assertEqual(st['total'],1)
            c=json.loads(api.cancel_images_autofill(m1))
            self.assertTrue(c['canceled']);self.assertTrue(reg['jobs'][key]['cancel'].is_set())
            self.assertIn('没有正在进行的补帧任务',json.loads(api.cancel_images_autofill(os.path.join(d,'ghost.safetensors')))['msg'])

class DownloadAllImagesTests(unittest.TestCase):
    def test_guardrails(self):
        api=make_api()
        self.assertIn('file not exists',json.loads(api.download_all_images(''))['msg'])
        with TemporaryDirectory() as d,TemporaryDirectory() as out:
            model=write_model(d,images=[])
            self.assertIn('no images in info',json.loads(api.download_all_images(model))['msg'])
            # 摊平后的等价攻击：没有 `<名>.images` 那层子目录可做 junction，攻击面是**权重所在目录自己**
            # 被换成指向别处的链接（`os.path.islink` 对 junction 恒为 False，靠的是 `_is_reparse_path`）。
            external=Path(out)/'archive';external.mkdir()
            write_model(str(external),'m2',[{'url':U0}])
            link=os.path.join(d,'nest')
            if not make_dir_link(link,str(external)):self.skipTest('本机无法创建符号链接/junction')
            r=json.loads(api.download_all_images(os.path.join(link,'m2.safetensors')))
            self.assertFalse(r['ok']);self.assertIn('已拒绝',r['msg'])
            self.assertEqual(sorted(p.name for p in external.iterdir()),['m2.civitai.info','m2.safetensors'],
                             '被拒时外部目录零写入')
        # 历史形状残留（`<名>.images` 是 junction）：手动「下载全部示例图」照常在窝里写新帧，
        # 既不能跟随那根链接，也不能因为旧目录不可用就整个功能失效（存量不搬家仍可用）。
        with TemporaryDirectory() as d,TemporaryDirectory() as out:
            model=write_model(d,'m2',[{'url':U0}])
            external=Path(out)/'archive';external.mkdir()
            if not make_dir_link(os.path.join(d,'m2.images'),str(external)):self.skipTest('本机无法创建符号链接/junction')
            def fake_img(url,dest,**kw):Path(dest).write_bytes(b'img');return True
            with patch.object(webui,'_download_image_limited',side_effect=fake_img),\
                 patch.object(webui,'_download_video',Mock()),\
                 patch.object(webui.shutil,'disk_usage',return_value=Mock(free=10**12)):
                r=json.loads(api.download_all_images(model))
            self.assertTrue(r['ok'],r)
            self.assertEqual(r['downloaded'],1)
            self.assertTrue((Path(d)/'m2_image_01.png').is_file(),'新帧落在窝里')
            self.assertEqual(list(external.iterdir()),[],'旧的 junction 一律不跟随')

    def test_happy_then_idempotent(self):
        api=make_api()
        with TemporaryDirectory() as d:
            model=write_model(d,images=[{'url':U0},{'url':V1,'imageUrl':POSTER1}])
            calls=[]
            def fake_img(url,dest,**kw):
                Path(dest).write_bytes(b'img');calls.append(('image',kw.get('max_bytes')));return True
            def fake_vid(url,dest,**kw):
                Path(dest).write_bytes(b'v'*2048);calls.append(('video',kw.get('max_bytes')));return True
            with patch.object(webui,'_download_image_limited',side_effect=fake_img),patch.object(webui,'_download_video',side_effect=fake_vid),\
                 patch.object(webui.shutil,'disk_usage',return_value=Mock(free=10**12)):
                r=json.loads(api.download_all_images(model))
            self.assertTrue(r['ok']);self.assertEqual((r['downloaded'],r['existing']),(3,0))
            self.assertEqual(sorted(calls),sorted([('image',20*MB),('image',20*MB),('video',100*MB)]))
            # 帧与权重同窝、名字带主干前缀（归属判据），`.images` 那一层不再被创建
            for name in ('m_image_01.png','m_image_02.jpg','m_video_02.mp4'):
                self.assertTrue((Path(d)/name).is_file(),name)
            self.assertFalse((Path(d)/'m.images').exists())
            self.assertEqual(r['dir'],os.path.abspath(d),'返回的目录就是权重所在目录')
            self.assertEqual(json.loads(api.get_img_dl_state())['done'],3)
            with patch.object(webui,'_download_image_limited',side_effect=AssertionError('已存在不得重下')),\
                 patch.object(webui,'_download_video',side_effect=AssertionError('已存在不得重下')):
                r2=json.loads(api.download_all_images(model))
            self.assertTrue(r2['ok']);self.assertEqual((r2['downloaded'],r2['existing']),(0,3))  # 已存在单独计，不虚报新下载


class CoversMultiTests(unittest.TestCase):
    def frames(self,api,d,images,size=220,n=3,name='m'):
        model=write_model(d,name,images)
        return json.loads(api.get_covers_multi([model],size=size,n=n))[model],model

    def test_local_first_no_remote_for_local_slots(self):
        api=make_api()
        with TemporaryDirectory() as d,patch.object(webui.posix_compat,'thumb_cache_dir',return_value=None):
            imgs=Path(d)/'m.images';imgs.mkdir()
            Image.new('RGB',(50,50),'red').save(imgs/'image_01.jpg')
            Image.new('RGB',(50,50),'green').save(imgs/'image_02.jpg')
            items,_=self.frames(api,d,[{'url':U0},{'url':U1},{'url':U2}])
        self.assertEqual(len(items),3)
        self.assertTrue(all(u.startswith('data:') for u,_ in items[:2]),items)
        self.assertEqual(items[2],['https://image.civitai.com/a/h2/width=460/f2.png',False])
        self.assertFalse(any('f0.png' in u or 'f1.png' in u for u,_ in items))  # 本地已落盘序号不再出远程 URL，同帧不重复
        self.assertFalse(any(v for _,v in items))

    def test_only_image_02_local_cover_still_suppresses_remote(self):
        # 同上口径的边界：<名>.images/ 只有 image_02.jpg（首帧缺、二帧在）时，
        # 该 local 封面即 info[1] 那帧，远程 f1 URL 也不应再出现（本地优先、同帧不重复）。
        # 曾以 xfail 钉住：封面只按文件路径 emitted 去重，序号分支条件落空后穿透到远程分支；
        # 现在按序号槽位抑制（cover_slot），这条转为正式回归守卫。
        api=make_api()
        with TemporaryDirectory() as d,patch.object(webui.posix_compat,'thumb_cache_dir',return_value=None):
            imgs=Path(d)/'m.images';imgs.mkdir()
            Image.new('RGB',(50,50),'green').save(imgs/'image_02.jpg')
            items,_=self.frames(api,d,[{'url':U0},{'url':U1}])
        self.assertFalse(any('f1.png' in u for u,_ in items),items)

    def test_all_video_model_returns_playable_src(self):
        api=make_api()
        with TemporaryDirectory() as d,patch.object(webui.posix_compat,'thumb_cache_dir',return_value=None):
            items,_=self.frames(api,d,[{'url':V1}])
            # 远程 mp4 直链 + isVideo=True + 第三格 poster（这条 info 没有 imageUrl，所以是空串）；
            # 绝不 thumb 化、绝不塞给 <img>。
            self.assertEqual(items,[[V1,True,'',0]])   # 第四格 = info.images[] 序号，抓帧回传按它落盘
            # info 带 imageUrl（新 info）→ poster 给到缩略档 URL，前端 <video poster> 与自动轮播都靠它
            items_p,_=self.frames(api,d,[{'url':V1,'imageUrl':POSTER1}])
            self.assertEqual(len(items_p),1)
            self.assertTrue(items_p[0][1])
            self.assertIn('width=%d'%webui._WATERFALL_THUMB_W,items_p[0][2],items_p[0][2])
            self.assertIn('poster1',items_p[0][2])
            model2=write_model(d,'m2',[{'url':V2}])
            vdir=Path(d)/'m2.images';vdir.mkdir();(vdir/'video_01.mp4').write_bytes(b'f'*4096)
            items2=json.loads(api.get_covers_multi([model2],size=220,n=3))[model2]
        self.assertEqual(len(items2),1)
        self.assertTrue(items2[0][0].startswith('file:///'),items2);self.assertTrue(items2[0][1])

    def test_local_first_frame_file_becomes_video_poster(self):
        # 缺陷 2 的本地侧：<名>.images/image_01.jpg 就是 video_01.mp4 的首帧（补帧/前端抓帧落的约定名）。
        # 以前本地 mp4 分支直接 return，连 poster 都不给 → 起播前一片空白。
        api=make_api()
        with TemporaryDirectory() as d,patch.object(webui.posix_compat,'thumb_cache_dir',return_value=None):
            model=write_model(d,'m',[{'url':V1}])
            idir=Path(d)/'m.images';idir.mkdir()
            (idir/'video_01.mp4').write_bytes(b'f'*4096)
            Image.new('RGB',(60,40),'red').save(idir/'image_01.jpg')
            items=json.loads(api.get_covers_multi([model],size=220,n=3))[model]
        # 视频项的首帧静图只归它自己：同一份字节不再以「独立静帧」身份出第二次。曾按字典序把
        # image_01.jpg 抓成封面挂在第 1 帧、视频帧再挂一份 poster —— 载荷翻倍，还把一段视频
        # 伪装成一帧照片（卡片主位已由 get_covers 出这张图，轮播里再叠一次纯属重复）。
        self.assertEqual(len(items),1,items)
        frame=items[0]
        self.assertTrue(frame[1],'视频帧仍要标 isVideo')
        self.assertTrue(frame[0].startswith('file:///'),frame[0])
        self.assertEqual(len(frame),4,'视频帧必须带 poster 与 info 序号两格')
        self.assertEqual(frame[3],0,'序号错一位就会把首帧写进别的帧的文件名')
        self.assertTrue(frame[2].startswith('data:image/jpeg;base64,'),frame[2][:60])

    def test_still_frames_still_lead_the_carousel(self):
        # 反面对照：视频在 info 里排第 2 帧时，第 1 帧的本地静帧照旧先出，首帧静图不会抢它的位。
        api=make_api()
        with TemporaryDirectory() as d,patch.object(webui.posix_compat,'thumb_cache_dir',return_value=None):
            model=write_model(d,'m',[{'url':U0},{'url':V1}])
            idir=Path(d)/'m.images';idir.mkdir()
            (idir/'video_02.mp4').write_bytes(b'f'*4096)
            Image.new('RGB',(60,40),'red').save(idir/'image_02.jpg')
            Image.new('RGB',(60,40),'blue').save(idir/'image_01.png')
            items=json.loads(api.get_covers_multi([model],size=220,n=3))[model]
        self.assertEqual(len(items),2,items)
        self.assertFalse(items[0][1],items[0])                          # 第 1 帧是静帧封面
        self.assertTrue(items[1][1],items[1])                           # 第 2 帧是视频
        self.assertEqual(items[1][3],1,'视频帧序号按 image_02 认，不是按张数')
        self.assertTrue(items[1][2].startswith('data:image/jpeg;base64,'))

class DetailAndBridgeTests(unittest.TestCase):
    def test_get_model_detail_video_entry_and_autofill_hook(self):
        api=make_api();api.cfg={}
        with TemporaryDirectory() as d:
            model=write_model(d,images=[{'url':U0},{'url':V1}])
            api._start_images_autofill=Mock(return_value={'started':False,'reason':'fixture'})
            result=json.loads(api.get_model_detail(model))
        covers=result['covers']
        by_url={c.get('url'):c for c in covers}
        self.assertEqual(by_url[U0]['type'],'image')
        self.assertEqual(by_url[V1]['type'],'video')                    # mp4 出 video 条目，不进 PIL 缩略管线
        self.assertEqual(by_url[V1]['orig_url'],V1)
        api._start_images_autofill.assert_called_once_with(model,'detail')  # 打开详情顺带排队补帧

    def test_video_stays_in_covers_after_its_poster_lands(self):
        # 补帧把首帧落成 image_01.jpg 之后，第二次打开详情绝不能因此把视频从 covers 里挤掉。
        # 曾按「本地图片张数」倒推占位序号，视频项的首帧静图也被算成一个静帧槽位，于是远程循环
        # `if i in local_img_slots: continue` 正好跳过那条视频——首帧刚落盘，视频反倒整个消失，
        # 而触发它的正是默认开启的首次打开补帧（等于本改动自己把自己要修的画面删了）。
        api=make_api();api.cfg={}
        with TemporaryDirectory() as d:
            model=write_model(d,'m',[{'url':V1}])
            idir=Path(d)/'m.images';idir.mkdir()
            (idir/'video_01.mp4').write_bytes(b'f'*4096)
            Image.new('RGB',(60,40),'red').save(idir/'image_01.jpg')
            api._start_images_autofill=Mock(return_value={'started':False,'reason':'fixture'})
            covers=json.loads(api.get_model_detail(model))['covers']
        vids=[c for c in covers if c.get('type')=='video']
        self.assertEqual(len(vids),1,covers)
        self.assertTrue(vids[0]['url'].startswith('file:///'),vids[0]['url'])
        self.assertTrue((vids[0].get('local_path') or '').endswith('video_01.mp4'),
                        '视频项必须带本地绝对路径：cft_describe_model 的 path 只读 local_path，'
                        '缺了它 AI 侧就只拿到 path:"" 和一条看不出是视频的条目')
        self.assertTrue(vids[0]['poster'].startswith('data:image/jpeg;base64,'),'首帧静图要跟着视频项一起出')
        self.assertEqual(len(covers),1,'首帧静图不许再立一张独立静帧封面（同一份字节出两次）')

    def test_gallery_preview_forwards_display_tier(self):
        self.assertEqual(webui._gallery_display_tier({}),(1440,80))
        self.assertEqual(webui._gallery_display_tier(None),(1440,80))
        self.assertEqual(webui._gallery_display_tier({'gallery_display_width':'脏'}),(1440,80))
        self.assertEqual(webui._gallery_display_tier({'gallery_display_width':10,'gallery_display_quality':20}),(256,40))
        self.assertEqual(webui._gallery_display_tier({'gallery_display_width':99999,'gallery_display_quality':200}),(4096,100))
        item={'url':U0,'width':2048};cfg={'gallery_display_width':1440,'gallery_display_quality':80}
        with patch.object(image_gallery,'preview',return_value={'ok':True}) as p:
            r=webui._gallery_preview(item,cfg)
        self.assertEqual(p.call_args.kwargs,{'max_width':1440,'quality':80});self.assertTrue(r['ok'])

        def legacy(item,cfg):return {'ok':'legacy-default-tier'}     # 上游没接档位时退回其默认，不丢帧
        with patch.object(image_gallery,'preview',legacy):
            self.assertEqual(webui._gallery_preview(item,cfg),{'ok':'legacy-default-tier'})

    def test_get_gallery_image_goes_through_tier_bridge(self):
        api=make_api();api._gallery_item=Mock(return_value={'url':U0,'width':2048})
        with patch.object(webui,'_gallery_preview',return_value={'ok':True,'downgraded':True}) as g:
            r=api.get_gallery_image('m.safetensors',0)
        self.assertTrue(r['ok']);self.assertEqual(g.call_args[0][1],api.cfg)
        with patch.object(webui,'_gallery_preview',side_effect=OSError('cdn down')):
            self.assertFalse(api.get_gallery_image('m.safetensors',0)['ok'])

    def test_info_images_normalization(self):
        api=make_api()
        with TemporaryDirectory() as d:
            model=write_model(d,images=[{'url':U0},'garbage',None])
            self.assertEqual(api._info_images(model),[{'url':U0}])
            (Path(d)/'m.civitai.info').write_text('{半截json',encoding='utf-8')
            self.assertEqual(api._info_images(model),[])
            self.assertEqual(api._info_images(os.path.join(d,'ghost.safetensors')),[])

class ConfigDefaultsTests(unittest.TestCase):
    # 钉住第 8/6 条的配置面
    def test_defaults_and_clamps(self):
        for key,value in [('gallery_cache_mb',8192),('image_max_mb',20),('video_max_mb',100),('fetch_deadline_s',120),
                          ('gallery_display_width',1440),('gallery_display_quality',80),('images_dir_autofill',True)]:
            self.assertEqual(config.DEFAULTS[key],value)
        cfg={'gallery_display_width':100,'gallery_display_quality':200,'image_max_mb':0,'video_max_mb':99999,
             'fetch_deadline_s':1,'gallery_cache_mb':1,'images_dir_autofill':False,'gallery_display_width2':0}
        config.normalize_ui_preferences(cfg)
        self.assertEqual((cfg['gallery_display_width'],cfg['gallery_display_quality']),(256,100))
        self.assertEqual((cfg['image_max_mb'],cfg['video_max_mb']),(1,4096))
        self.assertEqual((cfg['fetch_deadline_s'],cfg['gallery_cache_mb']),(5,64))
        self.assertFalse(cfg['images_dir_autofill'])
        cfg2={'gallery_display_width':'脏','gallery_display_quality':None,'fetch_deadline_s':'脏','images_dir_autofill':None}
        config.normalize_ui_preferences(cfg2)
        self.assertEqual((cfg2['gallery_display_width'],cfg2['gallery_display_quality'],cfg2['fetch_deadline_s']),(1440,80,120))
        self.assertTrue(cfg2['images_dir_autofill'])   # 只有显式 false 才关

class GuiDownloadCapTests(unittest.TestCase):
    # finding #1：gui 下载链路（设为封面 / 封面下载）必须与 webui/image_gallery 共用同一档上限与时限
    def test_consults_shared_cap_and_deadline(self):
        import gui
        with TemporaryDirectory() as d:
            dest=os.path.join(d,'cover.png')
            resp=FakeResp(b'\x89PNG'+b'x'*400)
            opener=Mock();opener.open=Mock(return_value=resp)
            cap=Mock(return_value=20*MB);dl=Mock(return_value=120.0)
            with patch('civitai_api.build_opener',return_value=opener),\
                 patch.object(image_gallery,'static_limit_bytes',cap),\
                 patch.object(image_gallery,'fetch_deadline_seconds',dl):
                ok=gui._download_image(U0,dest,cfg={'image_max_mb':20,'fetch_deadline_s':120})
            self.assertTrue(ok)
            cap.assert_called()   # 复用共享上限实现，不再自己 r.read() 无限读
            dl.assert_called()    # wall-clock 截止时间也来自同一处

    def test_respects_size_cap(self):
        import gui
        with TemporaryDirectory() as d:
            dest=os.path.join(d,'cover.png')
            # 2MB 的 PNG-magic 流，但 image_max_mb=1 → 必须中止、绝不落盘
            resp=FakeResp(b'\x89PNG'+b'x'*(2*MB))
            opener=Mock();opener.open=Mock(return_value=resp)
            with patch('civitai_api.build_opener',return_value=opener):
                ok=gui._download_image(U0,dest,cfg={'image_max_mb':1})
            self.assertFalse(ok)
            self.assertFalse(os.path.exists(dest),'超上限不得写出文件')

class SetModelCoverGuardTests(unittest.TestCase):
    # finding #2：设为封面写进用户模型目录，必须走补帧引入的 可写/重解析点 守卫
    def test_rejects_junction_model_dir(self):
        """摊平后的等价攻击是**窝目录自己**被换成链接：`.images` 那层挡箭牌没了，守卫要照拦。

        这条以前拿 `m.images` 当 junction 来测，摊平后封面根本不再往那层写，测试于是变成
        「PIL 解不开假字节所以失败」——守卫一次也没被走到，红绿都不说明问题。"""
        api=make_api();api.cfg={}
        with TemporaryDirectory() as d,TemporaryDirectory() as out:
            external=Path(out)/'archive';external.mkdir()
            write_model(str(external))                       # 权重真身在模型目录之外
            link=os.path.join(d,'nest')
            if not make_dir_link(link,str(external)):self.skipTest('本机无法创建符号链接/junction')
            model=os.path.join(link,'m.safetensors')
            written=[]
            def fake_dl(url,dest,**kw):written.append(dest);Path(dest).write_bytes(b'cover');return True
            with patch.object(webui,'_download_image',side_effect=fake_dl):
                r=api.set_model_cover(model,'',img_url=U0)
            self.assertFalse(r['ok'])
            self.assertIn('已拒绝',r['msg'],r)
            self.assertEqual(written,[],'守卫必须在下载前拦住，一次请求都不该发出去')
            self.assertEqual(sorted(p.name for p in external.iterdir()),
                             ['m.civitai.info','m.safetensors'],'外部目录零写入')

    def test_legacy_images_junction_gets_zero_writes(self):
        """当年那起事故留下的 `m.images` junction 仍然一处都不许写：封面现在落窝里，
        旧目录不参与，但「不跟随链接」这条不能因为形状变了就松掉。"""
        api=make_api();api.cfg={}
        with TemporaryDirectory() as d,TemporaryDirectory() as out:
            model=write_model(d)
            external=Path(out)/'archive';external.mkdir();(external/'marker.txt').write_text('keep',encoding='utf-8')
            if not make_dir_link(os.path.join(d,'m.images'),str(external)):self.skipTest('本机无法创建符号链接/junction')
            def fake_dl(url,dest,**kw):Path(dest).write_bytes(b'cover');return True
            with patch.object(webui,'_download_image',side_effect=fake_dl):
                r=api.set_model_cover(model,'',img_url=U0)
            self.assertFalse(r['ok'],'假字节过不了像素校验，绝不能报成成功')
            self.assertEqual([p.name for p in external.iterdir()],['marker.txt'],'历史 junction 目录零写入')

    def test_normal_local_cover_still_succeeds(self):
        api=make_api();api.cfg={}
        with TemporaryDirectory() as d:
            model=write_model(d)
            base=os.path.splitext(model)[0]
            local=Path(d)/'pick.png';Image.new('RGB',(50,50),'red').save(local)
            r=api.set_model_cover(model,str(local))
            self.assertTrue(r['ok'],r)
            self.assertTrue(os.path.isfile(base+'.png'),'封面落 <模型>.png')
            self.assertFalse(os.path.isfile(base+'.preview.png'),'自定义封面不得新建 WebUI preview')
            self.assertFalse(os.path.isfile(base+'.cover.png'),'不再写历史 .cover.png')

    def test_legacy_cover_is_dropped_after_rewrite(self):
        """旧 .cover.* 在封面探测里优先级最高，重写后必须清掉，否则换封面不生效。"""
        api=make_api();api.cfg={}
        with TemporaryDirectory() as d:
            model=write_model(d)
            base=os.path.splitext(model)[0]
            Image.new('RGB',(60,40),'blue').save(base+'.cover.png')
            local=Path(d)/'pick.png';Image.new('RGB',(50,50),'red').save(local)
            r=api.set_model_cover(model,str(local))
            self.assertTrue(r['ok'],r)
            self.assertTrue(os.path.isfile(base+'.png'))
            self.assertFalse(os.path.exists(base+'.cover.png'),'旧 .cover.* 必须清掉')
            self.assertEqual(r['cover'],base+'.png')

    def test_existing_webui_preview_is_overwritten_in_place(self):
        api=make_api();api.cfg={}
        with TemporaryDirectory() as d:
            model=write_model(d)
            base=os.path.splitext(model)[0]
            Image.new('RGB',(60,40),'blue').save(base+'.preview.png')
            local=Path(d)/'pick.png';Image.new('RGB',(50,50),'red').save(local)
            r=api.set_model_cover(model,str(local))
            self.assertTrue(r['ok'],r)
            self.assertTrue(os.path.isfile(base+'.preview.png'))
            self.assertFalse(os.path.isfile(base+'.png'),'已有 WebUI 预览时不再新建 <模型>.png')

class ExclusiveTmpTests(unittest.TestCase):
    """finding #3 的落地口径：独占创建要挡的是「目录 / 链接」这类预置陷阱；上次中断留下的普通 .tmp
    必须清掉重来——一律拒绝会让那一张图永远补不进去（补帧每次打开详情都会重试同一批目标）。"""

    def _run(self, fn, dest, data):
        with patch('civitai_api.build_opener', return_value=fake_opener(data)):
            return fn(U0, dest, proxy=None, verify=True)

    def _writers(self):
        import gui
        return ((gui._download_image, 'c.png', b'\x89PNG' + b'x' * 400),
                (webui._download_image_limited, 'c.png', b'\x89PNG' + b'x' * 400),
                (webui._download_video, 'c.mp4', b'v' * 4096))

    def test_stale_plain_tmp_is_reclaimed(self):
        for fn, name, data in self._writers():
            with self.subTest(fn.__name__):
                with TemporaryDirectory() as d:
                    dest = os.path.join(d, name); tmp = Path(dest + '.tmp')
                    tmp.write_bytes(b'STALE-FROM-KILLED-PROCESS')
                    self.assertTrue(self._run(fn, dest, data), '普通残留 .tmp 必须清掉重来，不能永久失败')
                    self.assertTrue(os.path.isfile(dest))
                    self.assertFalse(tmp.exists())

    def test_directory_at_tmp_is_refused_without_touching_anything(self):
        for fn, name, data in self._writers():
            with self.subTest(fn.__name__):
                with TemporaryDirectory() as d:
                    dest = os.path.join(d, name); os.mkdir(dest + '.tmp')
                    self.assertFalse(self._run(fn, dest, data))
                    self.assertFalse(os.path.exists(dest))
                    self.assertTrue(os.path.isdir(dest + '.tmp'), '拒绝时绝不能删掉别人的东西')

    def test_symlink_tmp_is_refused_and_left_in_place(self):
        # 旧兜底是无条件 exists+unlink：它会把这根链接本身删掉，守卫沦为静默删除
        for fn, name, data in self._writers():
            with self.subTest(fn.__name__):
                with TemporaryDirectory() as d:
                    outside = Path(d) / 'outside.bin'; outside.write_bytes(b'victim')
                    link = os.path.join(d, name + '.tmp')
                    try:
                        os.symlink(str(outside), link)
                    except (OSError, SystemError):
                        self.skipTest('本机无法创建文件符号链接（需开发者模式或管理员）')
                    dest = os.path.join(d, name)
                    self.assertFalse(self._run(fn, dest, data))
                    self.assertTrue(os.path.islink(link), '拒绝时不能顺手删掉预置的链接')
                    self.assertEqual(outside.read_bytes(), b'victim')
                    self.assertFalse(os.path.exists(dest))

class DownloadAllImagesHonestCountsTests(unittest.TestCase):
    # finding #4：download_all_images 不得把「已存在」计入「新下载」
    def test_new_and_existing_reported_separately(self):
        api=make_api()
        with TemporaryDirectory() as d:
            model=write_model(d,images=[{'url':U0},{'url':U1},{'url':U2}])
            def fake_img(url,dest,**kw):Path(dest).write_bytes(b'img');return True
            with patch.object(webui,'_download_image_limited',side_effect=fake_img),\
                 patch.object(webui.shutil,'disk_usage',return_value=Mock(free=10**12)):
                r=json.loads(api.download_all_images(model))
            self.assertTrue(r['ok'])
            self.assertEqual((r['downloaded'],r['existing']),(3,0),'首轮全是新下载')
            # 幂等第二轮：0 新下载、3 已存在
            with patch.object(webui,'_download_image_limited',side_effect=AssertionError('已存在不得重下')):
                r2=json.loads(api.download_all_images(model))
            self.assertTrue(r2['ok'])
            self.assertEqual((r2['downloaded'],r2['existing']),(0,3),'已存在必须单独计，不得混进新下载')

class RemoteThumbCacheTests(unittest.TestCase):
    """缺陷 1：瀑布流的远程帧以前只把 CDN 直链交给浏览器，软件侧零持久化 —— 第二次打开照样从头拉。
    现在同一档字节要永久落盘，第二次由 get_covers_multi 直接出 data:，且完全不再发请求。"""

    def _opener(self,data=None):
        """每次 .open() 现造一份响应。

        真实网络是每个连接一份字节；共享游标的 FakeResp 会被「后台入盘线程先读一遍」掏空，
        于是同一次测试里后一次 fetch 拿到 b''，结果就只看时序吃饭（入盘改成 256KB 分块读之后
        这条偶发变成常发，实测基线 6 遍全绿、改动后 4 遍红 1 遍）。"""
        body=data if data is not None else jpeg()
        opener=Mock();opener.open=Mock(side_effect=lambda *a,**k: FakeResp(body));return opener

    def test_second_read_is_pure_disk(self):
        api=make_api()
        with loose_appdir() as d,patch.object(webui.config,'APP_DIR',d),\
             patch.object(webui.posix_compat,'thumb_cache_dir',return_value=None),\
             patch('urllib.request.build_opener',return_value=self._opener()):
            model=write_model(d,'m',[{'url':U0}])
            first=json.loads(api.get_covers_multi([model],size=220,n=3))[model]
            self.assertTrue(first[0][0].startswith('https://'),first)     # 未入盘：仍给 CDN 缩略档，别拖慢首屏
            self.assertIn('width=%d'%webui._WATERFALL_THUMB_W,first[0][0])
            api.get_cover_b64(U0,webui._WATERFALL_THUMB_W)                # 浏览器/后台入盘队列做的同一件事
            with patch('urllib.request.build_opener',side_effect=AssertionError('命中磁盘缓存后不得再发请求')):
                second=json.loads(api.get_covers_multi([model],size=220,n=3))[model]
        self.assertTrue(second[0][0].startswith('data:image/jpeg;base64,'),second[0][0][:40])

    def test_cache_key_size_is_the_served_width(self):
        # 浏览器拿的那一档必须与我们落盘/查键的那一档同一个数，否则第二次永远不命中
        api=make_api()
        with TemporaryDirectory() as d,patch.object(webui.config,'APP_DIR',d),\
             patch.object(webui.posix_compat,'thumb_cache_dir',return_value=None),\
             patch('urllib.request.build_opener',return_value=self._opener()):
            api.get_cover_b64(U0,webui._WATERFALL_THUMB_W)
            hit=api._url_thumb_b64(U0,webui._WATERFALL_THUMB_W)
            miss=api._url_thumb_b64(U0,512)
            self.assertTrue(hit)
            self.assertEqual(miss,'','换一档就不该命中间一条缓存')
            self.assertTrue(os.path.isfile(api._detail_cache_path(U0,webui._WATERFALL_THUMB_W)))

    def test_oversize_tier_clamps_to_the_same_key_on_both_sides(self):
        # 夹取只在 _detail_cache_path 里做一次：读侧以前原样拼键、写侧先夹到 64..1024，
        # 越界的 size 于是永远读不到自己刚写下的那张（第二次打开照样跑网络）。
        api=make_api()
        self.assertEqual(api._detail_cache_path(U0,5000),api._detail_cache_path(U0,webui._THUMB_SIZE_MAX))
        self.assertEqual(api._detail_cache_path(U0,1),api._detail_cache_path(U0,webui._THUMB_SIZE_MIN))
        self.assertEqual(webui._thumb_size('脏'),webui._THUMB_SIZE_MAX)
        self.assertEqual(webui._thumb_size(None),webui._THUMB_SIZE_MAX)

    def test_detail_tier_is_what_the_front_end_asks_for(self):
        # 详情缩略条：后端出帧档位 == get_cover_b64 的默认 size == 前端补图那一档。
        # 三个数分叉时同一帧会被取两次、落盘两份，第二次打开详情还得再跑一趟网络。
        import inspect
        self.assertEqual(webui._DETAIL_THUMB_W,
                         inspect.signature(webui.Api.get_cover_b64).parameters['size'].default)
        self.assertEqual(webui._DETAIL_THUMB_W,webui._thumb_size(webui._DETAIL_THUMB_W))

    def test_image_max_mb_does_not_gate_the_thumbnail_fetch(self):
        # config.image_max_mb 管的是原图归档预算，能被设到 1MB。曾拿它当缩略图上限，
        # 设置一低就 `len(data) > cap` 直接返回 ''，瀑布流与详情的缩略图整片空白（静默的功能缺失）。
        big=Image.frombytes('RGB',(1200,1200),os.urandom(1200*1200*3))
        buf=__import__('io').BytesIO();big.save(buf,format='JPEG',quality=95);blob=buf.getvalue()
        self.assertGreater(len(blob),1024*1024,'夹具得真过 1MB 才钉得住这条')
        api=make_api({'image_max_mb':1})
        with TemporaryDirectory() as d,patch.object(webui.config,'APP_DIR',d),\
             patch.object(webui.posix_compat,'thumb_cache_dir',return_value=None),\
             patch('urllib.request.build_opener',return_value=self._opener(blob)):
            b64=api.get_cover_b64(U0,webui._WATERFALL_THUMB_W)
            self.assertTrue(b64,'原图上限压不到缩略图')
            self.assertEqual(api._url_thumb_b64(U0,webui._WATERFALL_THUMB_W),b64)

    def test_warm_requeues_after_the_queue_drains(self):
        # pending 必须在处理完后清掉：只加不减会让 256 键攒满，之后整条入盘链路永久哑掉。
        # 顺带钉住收工判定的锁顺序——put 挪进锁内、worker 取锁后再看队列，
        # 否则「worker 刚置 None 收工、这一单才被挂上」会让键留在 pending 里永远没人取。
        api=make_api()
        calls=[]
        with TemporaryDirectory() as d,patch.object(webui.config,'APP_DIR',d),\
             patch.object(api,'get_cover_b64',side_effect=lambda u,size: calls.append((u,size)) or 'x'):
            api._warm_url_thumb(U0,460)
            for _ in range(100):
                if calls:break
                time.sleep(0.05)
            reg=api._thumb_warm_registry()
            self.assertEqual(calls,[(U0,460)],calls)
            for _ in range(100):
                if not reg['pending']:break
                time.sleep(0.05)
            self.assertEqual(reg['pending'],set(),'取完就还，队列才排得进下一次')
            api._warm_url_thumb(U0,460)               # 同一个 URL 第二次仍要排得进去
            for _ in range(100):
                if len(calls)>=2:break
                time.sleep(0.05)
        self.assertEqual(calls,[(U0,460),(U0,460)],calls)

    def test_warm_queue_dedups_and_persists(self):
        api=make_api()
        calls=[]
        with TemporaryDirectory() as d,patch.object(webui.config,'APP_DIR',d),\
             patch.object(api,'get_cover_b64',side_effect=lambda u,size: calls.append((u,size)) or 'x'):
            api._warm_url_thumb(U0,460)
            api._warm_url_thumb(U0,460)          # 同一 URL 只排一次
            api._warm_url_thumb(U1,460)
            for _ in range(100):
                if len(calls)>=2:break
                time.sleep(0.05)
        self.assertEqual(sorted(calls),[(U0,460),(U1,460)],calls)

    def test_switch_off_disables_read_and_warm(self):
        api=make_api({'images_dir_autofill':False,'cache_detail_images':False})
        with TemporaryDirectory() as d,patch.object(webui.config,'APP_DIR',d),\
             patch.object(api,'get_cover_b64',return_value='ignored'):
            api._warm_url_thumb(U0,460)
            time.sleep(0.2)
            self.assertEqual(list(Path(d).rglob('*.jpg')),[])
            self.assertEqual(api._url_thumb_b64(U0,460),'','关掉开关后既不写也不读')

class SaveModelVideoPosterTests(unittest.TestCase):
    """缺陷 2 的落盘入口：老 info 没有 imageUrl，纯 stdlib 又解不了 H.264，首帧只能由浏览器抓了回传。"""

    def _b64(self, flat=False):
        """默认给「有画面」的帧：真照片必然多色高方差。纯色图是这条链路最主要的畸形输入，
        单独用 flat=True 造，别让所有用例都拿一张纯色图当正常样本（曾经就是这样的）。"""
        import io, base64
        buf = io.BytesIO()
        if flat:
            Image.new('RGB', (80, 50), (20, 40, 60)).save(buf, 'JPEG')
        else:
            im = Image.new('RGB', (80, 50))
            im.putdata([((x * 3) % 256, (y * 5) % 256, (x * y * 2) % 256)
                        for y in range(50) for x in range(80)])
            im.save(buf, 'JPEG')
        return base64.b64encode(buf.getvalue()).decode()

    def test_saves_under_agreed_name_and_is_read_back(self):
        api=make_api()
        with TemporaryDirectory() as d,patch.object(webui.posix_compat,'thumb_cache_dir',return_value=None):
            model=write_model(d,'m',[{'url':V1}])
            r=api.save_model_video_poster(model,0,'data:image/jpeg;base64,'+self._b64())
            self.assertTrue(r['ok'],r)
            dest=Path(d)/'m_image_01.jpg'          # 摊平：与补帧同一个约定名，就在权重旁边
            self.assertTrue(dest.is_file(),'必须落在与补帧同名的约定路径上')
            self.assertFalse((Path(d)/'m.images').exists(),'写入侧不得再产出 <主干>.images/')
            items=json.loads(api.get_covers_multi([model],size=220,n=3))[model]
            video=[f for f in items if len(f)>1 and f[1]][-1]
            self.assertTrue(video[2].startswith('data:image/jpeg;base64,'),'回传一次后详情/瀑布流就该出本地首帧')
            # 幂等：已有本地首帧就不覆盖
            before=dest.read_bytes()
            r2=api.save_model_video_poster(model,0,'data:image/jpeg;base64,'+self._b64())
            self.assertTrue(r2['ok'],r2);self.assertEqual(dest.read_bytes(),before)
            # 存量不搬家仍可用：只有历史 `<主干>.images/image_01.jpg` 的老模型，详情照样把它当首帧读出来
            old=write_model(d,'old',[{'url':V1}])
            legacy=Path(d)/'old.images';legacy.mkdir()
            Image.new('RGB',(60,40),'red').save(legacy/'image_01.jpg')
            items_old=json.loads(api.get_covers_multi([old],size=220,n=3))[old]
            video_old=[f for f in items_old if len(f)>1 and f[1]][-1]
            self.assertTrue(video_old[2].startswith('data:image/jpeg;base64,'),'历史形状的首帧必须仍被读出来')

    def test_solid_color_capture_is_rejected(self):
        # 画布在解码出画面之前 drawImage 不报错，端出来是一张纯黑（实测 4307B 单色图）。
        # 这张图一旦落盘：用户看到的「首帧空白」变成「首帧一块黑」，并且「已有首帧不覆盖」
        # 会把后端外壳取帧这条真出路永久挡死——所以必须在写盘前就拒掉。
        api=make_api()
        with TemporaryDirectory() as d:
            model=write_model(d,'m',[{'url':V1}])
            r=api.save_model_video_poster(model,0,'data:image/jpeg;base64,'+self._b64(flat=True))
            self.assertFalse(r['ok'],r)
            self.assertIn('纯色',r['msg'])
            self.assertFalse((Path(d)/'m_image_01.jpg').exists(),'纯色帧一个字节都不该写进模型目录')
            self.assertFalse((Path(d)/'m.images').exists(),'也绝不许为它新建历史子目录')

    def test_solid_color_left_by_older_build_is_replaced(self):
        # 已经写坏的历史文件：来一张真像素就该覆盖，否则「不覆盖」这条幂等守卫把用户锁死在黑图上。
        api=make_api()
        with TemporaryDirectory() as d:
            model=write_model(d,'m',[{'url':V1}])
            dest=Path(d)/'m_image_01.jpg'
            dest.write_bytes(jpeg())   # jpeg() 是纯色图：正是旧版留下的那种坏文件
            before=dest.read_bytes()
            r=api.save_model_video_poster(model,0,'data:image/jpeg;base64,'+self._b64())
            self.assertTrue(r['ok'],r)
            self.assertNotEqual(dest.read_bytes(),before,'纯色旧图必须被真像素换掉')
        # 存量形状里的坏首帧（旧版本写在 `<主干>.images/image_01.jpg`）同样不能被当成「已有画面」，
        # 新落点写好之后 collect 按序号只回新形状那一条，用户看到的就不再是那块黑。
        api=make_api()
        with TemporaryDirectory() as d:
            model=write_model(d,'m',[{'url':V1}])
            legacy=Path(d)/'m.images';legacy.mkdir();(legacy/'image_01.jpg').write_bytes(jpeg())
            r=api.save_model_video_poster(model,0,'data:image/jpeg;base64,'+self._b64())
            self.assertTrue(r['ok'],r)
            self.assertTrue((Path(d)/'m_image_01.jpg').is_file())
            got=example_media.collect(model,kinds=(example_media.IMAGE,))
            self.assertEqual([os.path.basename(p) for p,_,_ in got],['m_image_01.jpg'],
                             '同序号新旧并存时新形状赢，纯色旧图不能再出现在详情里')

    def test_rejects_non_video_index_and_bad_bytes(self):
        api=make_api()
        with TemporaryDirectory() as d:
            model=write_model(d,'m',[{'url':U0},{'url':V1}])
            self.assertFalse(api.save_model_video_poster(model,0,self._b64())['ok'],'静帧序号不收')
            self.assertFalse(api.save_model_video_poster(model,9,self._b64())['ok'],'越界序号不收')
            self.assertFalse(api.save_model_video_poster(model,1,'@@not-base64@@')['ok'])
            self.assertFalse(api.save_model_video_poster(model,1,'')['ok'])
            self.assertFalse(api.save_model_video_poster(os.path.join(d,'nope.safetensors'),1,self._b64())['ok'])
            self.assertFalse((Path(d)/'m.images').exists(),'静帧/越界/坏数据都不该建出目录')
            self.assertEqual([p.name for p in Path(d).glob('m_image_*')],[],'没收下的帧一个字节都不该落进窝')

    def test_junction_frame_dir_rejected_with_zero_external_writes(self):
        # 摊平后 `<名>.images` 不再是落点，等价攻击是**权重所在目录自己**是 junction（旧名
        # test_junction_images_dir_rejected_with_zero_external_writes 钉的那件事挪到这里）。
        api=make_api()
        with TemporaryDirectory() as d,TemporaryDirectory() as out:
            external=Path(out)/'archive';external.mkdir();(external/'marker.txt').write_text('keep',encoding='utf-8')
            write_model(str(external),'m',[{'url':V1}])
            link=os.path.join(d,'nest')
            if not make_dir_link(link,str(external)):self.skipTest('本机无法创建符号链接/junction')
            model=os.path.join(link,'m.safetensors')
            self.assertTrue(os.path.isfile(model))
            r=api.save_model_video_poster(model,0,'data:image/jpeg;base64,'+self._b64())
            self.assertFalse(r['ok'],r)
            self.assertIn('已拒绝',r['msg'])
            self.assertEqual(sorted(p.name for p in external.iterdir()),
                             ['m.civitai.info','m.safetensors','marker.txt'],
                             '被拒时绝不能往链接指向的目录写任何东西')

    def test_junction_frame_target_is_rejected_with_zero_external_writes(self):
        # 目录守卫放行后还剩目标这一关：`<主干>_image_01.jpg` 这个名字被预置成指向别处的链接时，
        # 抓帧回传必须拒收，而不是把 JPEG 写进链接那头。
        api=make_api()
        with TemporaryDirectory() as d,TemporaryDirectory() as out:
            external=Path(out)/'archive';external.mkdir();(external/'marker.txt').write_text('keep',encoding='utf-8')
            model=write_model(d,'m',[{'url':V1}])
            dest=webui._frame_file(os.path.splitext(model)[0],'image',1,'.jpg')
            planted=False
            try:
                os.symlink(str(external/'payload.jpg'),dest);planted=True
            except (OSError,SystemError):
                planted=make_dir_link(dest,str(external))
            if not planted:self.skipTest('本机无法创建符号链接/junction')
            r=api.save_model_video_poster(model,0,'data:image/jpeg;base64,'+self._b64())
            self.assertFalse(r['ok'],r)
            self.assertEqual([p.name for p in external.iterdir()],['marker.txt'],'被拒时绝不能往链接指向的目录写任何东西')


class VideoPosterFillTests(unittest.TestCase):
    """真实库 107 个视频帧的 imageUrl 实测 100% 为空 —— 首帧只能由程序从本地原片里取。
    取帧能力在 video_thumb（Windows 外壳），这里钉的是补帧管线：什么时候排、幂等、失败不炸。"""

    def _targets(self,base,images,**kw):
        return webui._images_fill_targets(base,images,**kw)

    def test_poster_target_is_queued_regardless_of_video_target(self):
        # 首帧不排在它自己的原片后面：那条 19MB 的整片下不完，卡片就一直没画面。
        # 顺序由 _fill_pending_targets 统一成 静帧→首帧→原片（见 FillTargetsTests 的排序用例）。
        with TemporaryDirectory() as d:
            base=os.path.join(d,'m.safetensors')[:-len('.safetensors')]
            t=self._targets(base,[{'url':V1}],want_posters=True)
            kinds=[(k,os.path.basename(dest)) for k,_src,dest in t]
            # 摊平后的名字自带主干前缀（归属判据），序号尾部一字未改
            self.assertEqual(kinds,[('video','m_video_01.mp4'),('poster','m_image_01.jpg')],t)
            self.assertTrue(all(os.path.dirname(dest)==os.path.dirname(os.path.abspath(base)) for _,_,dest in t),t)
            self.assertEqual(t[1][1],'https://image.civitai.com/a/h1/width=%d/clip1.mp4'%webui._POSTER_VIDEO_TIER_W,
                             '本地没有原片时，首帧自己取小视频档，不引用这批的 video 目标')
            self.assertEqual([k for k,_,_ in webui._fill_pending_targets(t)],['poster','video'],
                             '补帧要先出画面再补整片')

    def test_no_poster_target_when_helper_unavailable_or_poster_exists(self):
        with TemporaryDirectory() as d:
            base=os.path.join(d,'m')
            self.assertEqual([k for k,_s,_dst in self._targets(base,[{'url':V1}],want_posters=False)],['video'])
            # info 自带 imageUrl 时首帧走远程下载，不再让外壳重复出一张
            self.assertEqual([k for k,_s,_dst in self._targets(base,[{'url':V1,'imageUrl':POSTER1}],want_posters=True)],['image','video'])

    def test_existing_video_without_poster_is_queued_locally(self):
        # 存量：原片早就在盘上、没有首帧 → 清单里要有 poster 项，且 _fill_pending_targets 认为它待办（零网络）
        with TemporaryDirectory() as d:
            base=os.path.join(d,'m')
            new_video=webui._local_video_file(base,1,'.mp4')       # 新形状：<主干>_video_01.mp4，就在窝里
            self.assertEqual(new_video,os.path.join(d,'m_video_01.mp4'))
            Path(new_video).write_bytes(b'f'*4096)
            t=self._targets(base,[{'url':V1}],want_videos=False,want_posters=True)
            self.assertEqual([k for k,_s,_dst in t],['poster'],t)
            self.assertEqual(t[0][1],new_video,'原片按新形状在窝里就被零网络取用')
            self.assertEqual([k for k,_s,_dst in webui._fill_pending_targets(t)],['poster'])
            poster=webui._frame_file(base,'image',1,'.jpg')
            self.assertEqual(poster,os.path.join(d,'m_image_01.jpg'))
            Path(poster).write_bytes(b'x'*2048)
            self.assertEqual(webui._fill_pending_targets(self._targets(base,[{'url':V1}],want_videos=False,want_posters=True)),[],
                             '已有首帧就不再排，重复打开详情零成本')
        # 同一条判据对**历史形状**的原片也要成立（用户决定不搬家，读侧两种形状都认）
        with TemporaryDirectory() as d:
            base=os.path.join(d,'m')
            legacy=os.path.join(base+'.images','video_01.mp4')
            Path(legacy).parent.mkdir();Path(legacy).write_bytes(b'f'*4096)
            t=self._targets(base,[{'url':V1}],want_videos=False,want_posters=True)
            self.assertEqual([(k,s,dst) for k,s,dst in t],[('poster',legacy,os.path.join(d,'m_image_01.jpg'))],t)
            self.assertEqual([k for k,_s,_dst in webui._fill_pending_targets(t)],['poster'],
                             '存量的原片 + 窝里还没有首帧 → 仍然要排一次零网络取帧')

    def test_run_calls_helper_and_counts_it(self):
        with TemporaryDirectory() as d:
            base=os.path.join(d,'m');vdir=webui._local_video_file(base,1,'.mp4')
            Path(vdir).write_bytes(b'f'*4096)
            poster=webui._frame_file(base,'image',1,'.jpg')
            def fake(src,dst,max_size=640,**kw):
                Path(dst).write_bytes(b'\xff\xd8fakejpeg');return True
            with patch.object(webui,'_fill_free_space_ok',return_value=(True,'')),\
                 patch('video_thumb.first_frame',side_effect=fake):
                stats=webui._images_fill_run(os.path.join(d,'m.safetensors'),
                                             [('poster',str(vdir),str(poster))],{})
            self.assertEqual(stats['downloaded'],1,stats);self.assertTrue(Path(poster).is_file())

    def test_run_survives_helper_failure(self):
        with TemporaryDirectory() as d:
            base=os.path.join(d,'m');vdir=webui._local_video_file(base,1,'.mp4')
            Path(vdir).write_bytes(b'f'*4096)
            poster=webui._frame_file(base,'image',1,'.jpg')
            with patch.object(webui,'_fill_free_space_ok',return_value=(True,'')),\
                 patch('video_thumb.first_frame',return_value=False),\
                 patch('video_thumb.last_error',return_value='外壳没有缩略图提供程序'):
                stats=webui._images_fill_run(os.path.join(d,'m.safetensors'),
                                             [('poster',str(vdir),str(poster))],{})
            self.assertEqual((stats['downloaded'],stats['failed']),(0,1),stats)
            self.assertFalse(Path(poster).exists())
            self.assertIn('外壳',stats['msg'],stats['msg'])

    def test_run_fetches_small_video_tier_then_deletes_it(self):
        # 远程首帧三步：取 width=460 的小视频档 → 外壳出帧 → 参考片即删。
        # 参考片必须落在我们自己的数据目录：模型目录里只该出现成品 `<主干>_image_NN.jpg`，不该留下半个视频。
        with TemporaryDirectory() as d:
            base=os.path.join(d,'m');poster=webui._frame_file(base,'image',1,'.jpg')
            appdir=Path(d)/'app';appdir.mkdir()
            tier=webui._civitai_thumb_url(V1,webui._POSTER_VIDEO_TIER_W)
            seen={}
            def fake_dl(url,dest,**kw):
                seen['url']=url;seen['dest']=dest;Path(dest).write_bytes(b'f'*2048);return True
            def fake_frame(src,dst,max_size=640,**kw):
                seen['src']=src
                self.assertTrue(Path(src).is_file(),'取帧时参考片必须还在盘上')
                self.assertFalse(str(src).startswith(str(Path(d)/'m.images')),'参考片不许写进模型目录')
                Path(dst).write_bytes(b'\xff\xd8jpeg');return True
            with patch.object(webui.config,'APP_DIR',str(appdir)),\
                 patch.object(webui,'_download_video',side_effect=fake_dl),\
                 patch.object(webui,'_fill_free_space_ok',return_value=(True,'')),\
                 patch('video_thumb.first_frame',side_effect=fake_frame):
                stats=webui._images_fill_run(str(Path(d)/'m.safetensors'),[('poster',tier,str(poster))],{})
            self.assertEqual(stats['downloaded'],1,stats)
            self.assertEqual(seen['url'],tier)
            self.assertTrue(str(seen['dest']).startswith(str(appdir)),seen['dest'])
            self.assertEqual([p.name for p in Path(d).glob('m_image_*')],['m_image_01.jpg'],
                             '模型目录里只留首帧，参考片不能残留')
            self.assertEqual([p.name for p in Path(d).glob('*.mp4')],[],'窝里也不许留下半个视频')
            self.assertFalse((Path(d)/'m.images').exists(),'不再建 <主干>.images 子目录')
            self.assertEqual(list(appdir.rglob('*.mp4')),[],'取完即删，数据目录里不留残条')

    def test_run_overwrites_solid_color_poster_but_keeps_a_good_one(self):
        # 盘上是纯色（旧版留下的坏首帧）→ first_frame(overwrite=True) 重取；盘上已有画面 → 一帧都不碰，
        # 记跳过而不是失败：排队之后、执行之前前端可能刚抓回一张好图，这时候覆盖就是抢走用户已经看到的画面。
        webui._flat_poster_needs_repair.repair_seen.clear()
        with TemporaryDirectory() as d:
            base=os.path.join(d,'m')
            clip=Path(d)/'clip.mp4';clip.write_bytes(b'f'*2048)
            bad=Path(webui._frame_file(base,'image',1,'.jpg'));bad.write_bytes(jpeg())
            good=Path(webui._frame_file(base,'image',2,'.jpg'));good.write_bytes(textured_jpeg())
            before=good.read_bytes()
            seen=[]
            def fake_frame(src,dst,max_size=640,overwrite=False):
                seen.append(bool(overwrite));Path(dst).write_bytes(textured_jpeg());return True
            with patch.object(webui,'_fill_free_space_ok',return_value=(True,'')), \
                 patch('video_thumb.first_frame',side_effect=fake_frame):
                stats=webui._images_fill_run(str(Path(d)/'m.safetensors'),
                        [('poster',str(clip),str(bad)),('poster',str(clip),str(good))],{})
            self.assertEqual(seen,[True],'只有纯色那张允许覆盖重取')
            self.assertEqual(good.read_bytes(),before,'有画面的首帧一个字节都不许动')
            self.assertEqual((stats['downloaded'],stats['skipped'],stats['failed']),(1,1,0),stats)
        webui._flat_poster_needs_repair.repair_seen.clear()

    def test_run_skips_poster_when_reference_fetch_fails(self):
        # 参考片没取到 = 这一帧留到下次，记跳过而不是失败（一次网络抖动不该说成两个坏消息）
        with TemporaryDirectory() as d:
            poster=Path(webui._frame_file(os.path.join(d,'m'),'image',1,'.jpg'))
            with patch.object(webui.config,'APP_DIR',str(Path(d)/'app')),\
                 patch.object(webui,'_download_video',return_value=False) as dl,\
                 patch.object(webui,'_fill_free_space_ok',return_value=(True,'')),\
                 patch('video_thumb.first_frame') as ff:
                stats=webui._images_fill_run(str(Path(d)/'m.safetensors'),[('poster',V1,str(poster))],{})
            self.assertEqual((stats['downloaded'],stats['failed'],stats['skipped']),(0,0,1),stats)
            dl.assert_called_once();ff.assert_not_called()
            self.assertFalse(poster.exists())
            self.assertIn('首帧参考片没取到',stats['msg'],stats['msg'])

    def test_video_bytes_progress_reaches_the_row(self):
        # done 只在整片落盘后才加一；一条原片实测 8.9~19MB，中途不报字节就等于"卡住"（用户报的现象）
        with TemporaryDirectory() as d:
            # 清单里的落点一律由生产侧的构造器给出（摊平后就在窝里），别在测试里手抄形状
            dest=webui._local_video_file(os.path.join(d,'m'),1,'.mp4')
            self.assertEqual(dest,os.path.join(d,'m_video_01.mp4'))
            state={}
            def feed(url,dl_dest,**kw):
                cb=kw.get('progress')
                self.assertTrue(callable(cb),'下载器没拿到进度回调')
                for got in (262144,1048576,3145728):cb(got)
                Path(dl_dest).write_bytes(b'v'*2048);return True
            with patch.object(webui,'_download_video',side_effect=feed),\
                 patch.object(webui,'_fill_free_space_ok',return_value=(True,'')):
                webui._images_fill_run(str(Path(d)/'m.safetensors'),[('video',V1,dest)],{},state=state)
            self.assertIn('视频原片',state['msg'],state['msg'])
            self.assertIn('已收 3.0MB',state['msg'],state['msg'])

class MediaRootsForBridgeTests(unittest.TestCase):
    """/api/media 的允许目录必须含模型库根——浏览器兜底模式的本地视频全靠它。

    实测配置：media_roots 为空、models_dirs 四个根。白名单只给资源库根时，
    窝里的 `<主干>_video_NN.mp4`（以及存量 `<名>.images/video_NN.mp4`）一律 403：症状与
    「file:/// 被 Chromium 拒载」一模一样，只是错从浏览器侧挪到服务端侧，只看前者的验收会绿着漏掉这一条。"""

    def test_model_roots_are_merged(self):
        with TemporaryDirectory() as d:
            api=make_api({'images_dir_autofill':True,'media_roots':[],'models_dirs':[d]})
            roots=api._media_roots_for_bridge()
            self.assertTrue(any(os.path.realpath(r)==os.path.realpath(d) for r in roots),roots)

    def test_library_roots_still_pass_through(self):
        with TemporaryDirectory() as d:
            lib=Path(d)/'lib';lib.mkdir();models=Path(d)/'models';models.mkdir()
            api=make_api({'images_dir_autofill':True,'media_roots':[str(lib)],'models_dirs':[str(models)]})
            roots=[os.path.realpath(r) for r in api._media_roots_for_bridge()]
            self.assertIn(os.path.realpath(lib),roots,'资源库根不能被合并挤掉')
            self.assertIn(os.path.realpath(models),roots)

    def test_unreachable_root_doesnt_break_the_list(self):
        with TemporaryDirectory() as d:
            api=make_api({'images_dir_autofill':True,'media_roots':[],
                          'models_dirs':[str(Path(d)/'gone'),str(d)]})
            roots=api._media_roots_for_bridge()
            self.assertTrue(any(os.path.realpath(r)==os.path.realpath(d) for r in roots),roots)
            self.assertFalse(any('gone' in r for r in roots),'不可达的根不进白名单')


class FlatFrameTests(unittest.TestCase):
    """纯色判据本身：后端读的是 JPEG 字节、前端读的是画布，阈值一致但像素来源不同，
    所以这里只钉后端这一侧在真实编码结果上的结论。"""

    def _bytes(self,paint,w=64,h=64):
        import io
        im=Image.new('RGB',(w,h));paint(im)
        buf=io.BytesIO();im.save(buf,'JPEG',quality=82);return buf.getvalue()

    def test_solid_black_and_white_are_flat(self):
        # 实测形状就是这张：浏览器在解出画面之前回传了一张 4307 字节的纯黑 JPEG。
        black=self._bytes(lambda im:im.paste((0,0,0),(0,0,im.width,im.height)))
        white=self._bytes(lambda im:im.paste((255,255,255),(0,0,im.width,im.height)))
        self.assertTrue(image_gallery.is_flat_image(black),'纯黑 JPEG 必须判成没有画面')
        self.assertTrue(image_gallery.is_flat_image(white))

    def test_real_frame_is_not_flat(self):
        def grad(im):
            for y in range(im.height):
                for x in range(im.width):
                    im.putpixel((x,y),((x*7)%256,(y*11)%256,(x*y)%256))
        self.assertFalse(image_gallery.is_flat_image(self._bytes(grad)),'有画面的帧不许判成空白')

    def test_unreadable_bytes_are_not_flat(self):
        # 「读不出」不等于「纯色」：判错会让整批补帧跳过，等于又造一处静默的功能缺失。
        self.assertFalse(image_gallery.is_flat_image(b'not an image'))
        self.assertFalse(image_gallery.is_flat_image(b''))
        self.assertFalse(image_gallery.is_flat_image_file(''))
        with TemporaryDirectory() as d:
            p=Path(d)/'x.jpg';p.write_bytes(b'garbage')
            self.assertFalse(image_gallery.is_flat_image_file(str(p)))


class MaxImagesPerModelTests(unittest.TestCase):
    """max_images_per_model 以前是个全仓没人读的死开关（2026-10-27 实战调演：模型 2947136 每个版本
    info 里有 10 张示例图，盘上只有 1 张 .preview.png，连 <名>.images 目录都没有）。
    现在它管住两条自动路径（下载完成、打开详情），手动的「下载全部示例图」按字面意思不受限。"""

    def ten_images(self):
        return [{'url': 'https://image.civitai.com/a/h%d/original=true/f%d.png' % (i, i)} for i in range(10)]

    def test_autofill_stops_at_the_cap(self):
        api = make_api({'images_dir_autofill': True, 'max_images_per_model': 3})
        with TemporaryDirectory() as d:
            model = write_model(d, images=self.ten_images())
            with patch.object(webui, '_images_fill_run',
                              return_value={'downloaded': 0, 'failed': 0, 'skipped': 0, 'msg': ''}), \
                 patch.object(webui.threading, 'Thread', return_value=Mock()):
                r = api._start_images_autofill(model)
            self.assertTrue(r['started'], r)
            self.assertEqual(r['total'], 3, '自动补齐只下设置的那几张')

    def test_zero_cap_declines_and_names_the_setting(self):
        api = make_api({'images_dir_autofill': True, 'max_images_per_model': 0})
        with TemporaryDirectory() as d:
            model = write_model(d, images=self.ten_images())
            r = api._start_images_autofill(model)
            self.assertFalse(r['started'])
            self.assertIn('示例图数', r['reason'])
            self.assertFalse(os.path.isdir(os.path.splitext(model)[0] + '.images'), '判不补就不该建目录')

    def test_dirty_value_falls_back_to_default(self):
        self.assertEqual(webui._max_images_per_model({'max_images_per_model': 'abc'}), 5)
        self.assertEqual(webui._max_images_per_model({'max_images_per_model': None}), 5)
        self.assertEqual(webui._max_images_per_model({}), 5)
        self.assertEqual(webui._max_images_per_model({'max_images_per_model': -9}), 0)
        self.assertEqual(webui._max_images_per_model({'max_images_per_model': 9999}), 200)
        self.assertEqual(webui._max_images_per_model({'max_images_per_model': '7'}), 7)

    def test_manual_download_all_ignores_the_cap(self):
        api = make_api({'images_dir_autofill': True, 'max_images_per_model': 2})
        with TemporaryDirectory() as d:
            model = write_model(d, images=self.ten_images())

            def fake_img(url, dest, **kw):
                Path(dest).write_bytes(b'img')
                return True
            with patch.object(webui, '_download_image_limited', side_effect=fake_img), \
                 patch.object(webui.shutil, 'disk_usage', return_value=Mock(free=10 ** 12)):
                r = json.loads(api.download_all_images(model))
            self.assertTrue(r['ok'])
            self.assertEqual(r['downloaded'], 10, '手点「下载全部示例图」就是全部，设置里的张数不管这条')

    def test_image_limit_counts_stills_not_videos(self):
        with TemporaryDirectory() as d:
            base = os.path.join(d, 'm')
            images = [{'url': U0}, {'url': V1, 'type': 'video'}, {'url': U2}]
            t = webui._images_fill_targets(base, images, image_limit=1, want_posters=False)
            self.assertEqual([k for k, _, _ in t], ['image', 'video'],
                             '张数只管图片，视频原片另按 video_limit')
            self.assertTrue(t[0][2].endswith('image_01.png'))
            self.assertTrue(t[1][2].endswith('video_02.mp4'))

    def _bare_task(self, model):
        class T(object):
            pass
        task = T()
        task.info = {}
        task.dest_dir = os.path.dirname(model)
        task.filename = os.path.basename(model)
        task.verification_status = ''
        task.actual_sha256 = ''
        return task

    def test_download_done_queues_example_fill(self):
        """下载完成就是要把示例图排进补帧队列 —— 扩展/桥发起的下载永远不会打开详情。"""
        api = make_api({'images_dir_autofill': True, 'max_images_per_model': 5,
                        'gen_metadata': False, 'archive_comments': False, 'download_cover': False})
        api.log_error = Mock()
        api.dl = Mock()
        api._cache_history_task = Mock()
        api._journal_update_status = Mock()
        with TemporaryDirectory() as d:
            model = write_model(d, images=self.ten_images())
            task = self._bare_task(model)
            api._start_images_autofill = Mock(return_value={'started': True, 'total': 5})
            api._handle_dl_done(task)
            api._start_images_autofill.assert_called_once_with(model, 'download', want_videos=True)
            self.assertIn('examples', task.info['postprocess']['stages'])
            self.assertTrue(task.info['postprocess']['done'])

    def test_example_fill_does_not_rerun_the_video_stage(self):
        """mp4 由 video 阶段负责时，示例图补齐只补静帧与首帧，不能把同一条视频再拉一遍。"""
        def build(cover_cfg):
            api = make_api({'images_dir_autofill': True, 'max_images_per_model': 5,
                            'gen_metadata': False, 'archive_comments': False,
                            'download_cover': cover_cfg})
            api.log_error = Mock()
            api.dl = Mock()
            api._cache_history_task = Mock()
            api._journal_update_status = Mock()
            api._start_images_autofill = Mock(return_value={'started': True})
            return api
        with TemporaryDirectory() as d:
            model = write_model(d, images=[{'url': U0}, {'url': V1, 'type': 'video'}])
            api = build(True)
            api._handle_dl_done(self._bare_task(model))
            self.assertFalse(api._start_images_autofill.call_args.kwargs['want_videos'],
                             'video 阶段在跑，补齐链路就不该再要 mp4')
            api2 = build(False)
            api2._handle_dl_done(self._bare_task(model))
            self.assertTrue(api2._start_images_autofill.call_args.kwargs['want_videos'],
                            '关掉的确实是 download_cover，此时视频要由补齐链路负责')

    def test_repair_fills_examples_synchronously(self):
        """重跑收尾要等图片真落完才写完成标记，异步排队会让 AI 误判「已补完」。"""
        api = make_api({'images_dir_autofill': True, 'max_images_per_model': 5,
                        'gen_metadata': False, 'archive_comments': False, 'download_cover': False})
        api.log_error = Mock()
        api.dl = Mock()
        api._cache_history_task = Mock()
        api._journal_update_status = Mock()
        with TemporaryDirectory() as d:
            model = write_model(d, images=self.ten_images())
            task = self._bare_task(model)
            api._start_images_autofill = Mock()
            api._fill_examples_now = Mock(return_value={'filled': True, 'downloaded': 5})
            api._handle_dl_done(task, ['examples'], repair=True)
            # stages=['examples'] 里没有 video，所以视频归补齐链路自己管
            api._fill_examples_now.assert_called_once_with(model, want_videos=True)
            api._start_images_autofill.assert_not_called()

    def test_fill_examples_now_respects_cap_and_guards(self):
        api = make_api({'images_dir_autofill': True, 'max_images_per_model': 4})
        with TemporaryDirectory() as d:
            model = write_model(d, images=self.ten_images())
            with patch.object(webui, '_images_fill_run',
                              return_value={'total': 4, 'downloaded': 4, 'failed': 0, 'skipped': 0, 'msg': ''}) as run:
                r = api._fill_examples_now(model)
            self.assertTrue(r['filled'])
            self.assertEqual(len(run.call_args.args[1]), 4, '同步补齐走同一个张数上限')
            # 第二次：盘上没有（假 _images_fill_run 没写文件），依然按上限排
            self.assertTrue(api._fill_examples_now(model)['filled'])
            missing = api._fill_examples_now(os.path.join(d, 'ghost.safetensors'))
            self.assertFalse(missing['filled'])
            self.assertIn('不存在', missing['reason'])


if __name__=='__main__':unittest.main()
