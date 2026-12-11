import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from webui import Api

class DownloadActionsTests(unittest.TestCase):
 def api(self):
  a=Api.__new__(Api);a.cfg={};return a
 def test_hud_toggle_uses_hidden_state(self):
  a=self.api();h=Mock();h.window=object();h._hidden_requested=False;h.show.return_value={'ok':True};a._download_hud=h
  self.assertEqual(a.download_hud_control('toggle'),{'ok':True,'visible':False});h.hide.assert_called_once()
  h._hidden_requested=True;self.assertEqual(a.download_hud_control('toggle'),{'ok':True,'visible':True});h.show.assert_called_once()
 def test_live_failed_task_reuses_identity(self):
  a=self.api();import threading
  t=SimpleNamespace(id='failed',status='error');a.dl=SimpleNamespace(_lock=threading.Lock(),tasks=[t],get_history=lambda:[{'id':'failed','status':'error'}],retry_task=Mock())
  self.assertTrue(a.history_retry('failed')['ok']);a.dl.retry_task.assert_called_once_with(t)
  t.status='pending';self.assertFalse(a.history_retry('failed')['ok'])
 def test_archived_retry_exact_file(self):
  a=self.api();import threading
  a.dl=SimpleNamespace(_lock=threading.Lock(),tasks=[],get_history=lambda:[{'id':'f','status':'error','model_id':1,'version_id':2,'file_id':3,'dest_dir':'X:/models'}])
  v={'id':2};f={'id':3};a.api=Mock();a.api.get_model_version.return_value=v;a.api.model_files.return_value=[f];a._enqueue_one=Mock(return_value={'ok':True})
  self.assertTrue(a.history_retry('f')['ok']);self.assertEqual(a._enqueue_one.call_args.args[3:],(v,f,1))
  self.assertEqual(a._enqueue_one.call_args.kwargs.get('_task_id'),'f')
  a.api.model_files.return_value=[{'id':4}];a._enqueue_one.reset_mock();self.assertFalse(a.history_retry('f')['ok']);a._enqueue_one.assert_not_called()
 def test_history_retry_many_dedupes_and_reports_skips(self):
  a=self.api();a.dl=SimpleNamespace(get_history=lambda:[
   {'id':'a','status':'error'},{'id':'b','status':'canceled'},{'id':'done','status':'done'}])
  a.history_retry=Mock(side_effect=[{'ok':True},{'ok':False,'msg':'原文件不可用'}])
  out=a.history_retry_many(['a','b','a','done','missing'])
  self.assertTrue(out['ok']);self.assertEqual((out['queued'],out['failed'],out['skipped']),(1,1,2))
  self.assertEqual([call.args[0] for call in a.history_retry.call_args_list],['a','b'])
 def test_history_retry_many_requires_ids(self):
  a=self.api();self.assertFalse(a.history_retry_many([])['ok']);self.assertFalse(a.history_retry_many('a')['ok'])
 def test_history_pages_and_searches_server_side(self):
  a=self.api();a._history_migration_started=True;rows=[
   {'id':'1','filename':'alpha.safetensors','status':'error','dest_dir':'X','modelName':'Alpha','error':'HTTP 500'},
   {'id':'2','filename':'beta.safetensors','status':'done','dest_dir':'X','modelName':'Beta','error':''},
   {'id':'3','filename':'gamma.safetensors','status':'canceled','dest_dir':'X','modelName':'Gamma','error':''}]
  a.dl=SimpleNamespace(tasks=[],_active_ids=set(),get_history=lambda:rows,persistence_error='')
  page=a.get_download_history(page=1,page_size=2)
  self.assertEqual((len(page['items']),page['total'],page['all_total'],page['pages'],page['paged']),(2,3,3,2,True))
  self.assertEqual([r['id'] for r in a.get_download_history(page=2,page_size=2)['items']],['3'])
  self.assertEqual([r['id'] for r in a.get_download_history(page=1,page_size=2,q='beta')['items']],['2'])
  self.assertEqual([r['id'] for r in a.get_download_history(page=1,page_size=2,q='失败')['items']],['1'])
  legacy=a.get_download_history()
  self.assertEqual(len(legacy['items']),3);self.assertFalse(legacy['paged'])
  limited=a.get_download_history(limit=2)
  self.assertEqual((len(limited['items']),limited['total']), (2,3))
  self.assertEqual([r['id'] for r in a.get_download_history(limit=5,status='error')['items']],['1'])
  a.dl=SimpleNamespace(tasks=[],_active_ids=set(),get_history=lambda:[{'id':'4','status':'done','dest_dir':'X','filename':'lean.safetensors'}],persistence_error='')
  lean=a.get_download_history(limit=1,enrich=False)
  self.assertNotIn('file_exists',lean['items'][0])
 def test_history_projection_enriches_only_requested_rows(self):
  from unittest.mock import patch
  a=self.api();a._history_migration_started=True
  rows=[{'id':str(i),'status':'done','dest_dir':'X','filename':str(i)+'.safetensors'} for i in range(200)]
  a.dl=SimpleNamespace(tasks=[],_active_ids=set(),get_history=lambda:rows,persistence_error='')
  calls=[]
  with patch('webui.os.path.isfile', side_effect=lambda p: calls.append(p) or False):
   out=a.get_download_history(limit=10)
  self.assertEqual(len(out['items']),10)
  self.assertLessEqual(len(calls),20)
 def test_legacy_without_identity_never_guesses(self):
  a=self.api();import threading
  a.dl=SimpleNamespace(_lock=threading.Lock(),tasks=[],get_history=lambda:[{'id':'old','status':'error'}]);self.assertFalse(a.history_retry('old')['ok'])
if __name__=='__main__':unittest.main()
