# -*- coding: utf-8 -*-
"""详情远程静帧：磁盘已有缩略档就内联，未命中不阻塞、不额外回源。"""
import base64,json,sys,unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import config,webui

URL='https://image.civitai.com/auth123/hashabc/original=true/img.png'

class DetailCoverThumbTests(unittest.TestCase):
    def _api(self,d):
        api=webui.Api.__new__(webui.Api)
        api.cfg={"cache_detail_images":True,"cache_original_images":True,"image_max_mb":20,
                 "video_max_mb":100,"fetch_deadline_s":120,"gallery_display_width":1440,
                 "gallery_display_quality":80,"proxy_enabled":False,"ssl_verify":True,
                 "models_dir":d,"models_dirs":[d],"images_dir_autofill":False}
        return api

    def _model(self,d):
        model=Path(d)/"m.safetensors";model.write_bytes(b"fixture")
        (Path(d)/"m.civitai.info").write_text(json.dumps({"name":"m","images":[
            {"url":URL,"width":2048,"height":1536}]}),encoding="utf-8")
        return model

    def test_cached_thumb_is_inlined(self):
        with TemporaryDirectory() as d, patch.object(config,"APP_DIR",d):
            api=self._api(d);model=self._model(d)
            cache=api._detail_cache_path(URL,512)
            Path(cache).parent.mkdir(parents=True,exist_ok=True)
            Path(cache).write_bytes(b"cached-jpeg")
            detail=json.loads(api.get_model_detail(str(model)))
            cover=next(c for c in detail["covers"] if c.get("url")==URL)
            self.assertEqual(cover.get("thumb"),
                             "data:image/jpeg;base64,"+base64.b64encode(b"cached-jpeg").decode())

    def test_uncached_thumb_stays_empty_without_network(self):
        with TemporaryDirectory() as d, patch.object(config,"APP_DIR",d):
            api=self._api(d);model=self._model(d)
            asked=[]
            with patch.object(webui.Api,"_warm_url_thumb",side_effect=lambda *a:asked.append(a)), \
                 patch.object(webui.Api,"get_cover_b64",side_effect=AssertionError("no network")):
                detail=json.loads(api.get_model_detail(str(model)))
            cover=next(c for c in detail["covers"] if c.get("url")==URL)
            self.assertEqual(cover.get("thumb"),"")
            self.assertEqual(asked,[])

if __name__=="__main__":
    unittest.main()
