"""Narrowing what may be sent must not rely on a provider obeying a prompt."""
import json
import unittest
import agent_sharing as sharing
import store
import test_studio_assistant as fixture

class SharingBoundaries(unittest.TestCase):
    def setUp(self):
        case=self.example=fixture.StudioAssistant()
        case.setUp()
        self.addCleanup(case.doCleanups)

    def test_complete_history_preview_is_the_sent_history(self):
        s=self.example
        for scope,answer,notes in (('workspace','WORKSPACE-WIDE',False),('review','REVIEW-WIDE',False),('document','DOC-WIDE',False),
                                   ('page','PRIVATE NOTE USED',True),('page','FIRST PAGE ONLY',False)):
            self.assertEqual(s.send([[fixture.text(answer)]],scope=scope,notes=notes)['status'],'applied')
        s.requests.clear()
        opts={'scope':'page','history':True}
        preview=s.op('assistant_sharing',context=s.ctx,sharing=opts)
        self.assertEqual([t['assistant'] for t in preview['history']],['FIRST PAGE ONLY'])
        s.send([[fixture.text()]],**opts)
        body=json.loads(s.requests[0]['input'][0]['content'])
        self.assertEqual(body['recent_chat'],preview['history'])
        for t in ('WORKSPACE-WIDE','DOC-WIDE','REVIEW-WIDE','PRIVATE NOTE USED','PRIVATE-OWNER','UNSHARED-PAGE'):
            self.assertNotIn(t,json.dumps(body))

    def test_record_and_view_declarations_respect_scope(self):
        s=self.example
        with store.connection() as db:settings=sharing.parse(db,s.session,s.ctx,{'scope':'page'})
        for name,args in [('agent_focus',dict(action='view',review='R',id='C2')),
                          ('open_view',dict(comment='C2')),('open_view',dict(mode='register')),
                          ('open_view',dict(doc='D',page=2)),('comment_get',dict(review='R',id='C2')),
                          ('open_view',dict(find='confidential')),('source_native',dict(review='R',id='D'))]:
            with self.subTest(tool=name,args=args),self.assertRaises(store.Problem):sharing.check(name,args,s.ctx,settings)
        a={'surface':'read','panel':'pages'}
        sharing.check('open_view',a,s.ctx,settings)
        self.assertEqual((a['review'],a['doc'],a['page']),('R','D',1))
        a={'review':'R','id':'D','query':'Main'}
        sharing.check('source_find',a,s.ctx,settings)
        self.assertEqual(a['page'],1)
        self.assertFalse(sharing.allowed('catalog',dict(settings,scope='review'),False))

    def test_detached_attachment_is_not_silently_shared_again(self):
        row={'message':'old','answer':'OLD EXCERPT','status':'applied','context':self.example.ctx,
             'sharing':{'scope':'review','attachments':True,'file_ids':['F1']}}
        settings=dict(scope='review',notes=True,attachments=True,history=True,file_ids=['F2'])
        self.assertFalse(sharing.history([row],self.example.ctx,settings))
        settings['file_ids'].append('F1')
        self.assertEqual(len(sharing.history([row],self.example.ctx,settings)),1)

    def test_scope_specific_history_only_includes_matching_documents(self):
        rows=[dict(message='message',answer='other',status='applied',context=dict(self.example.ctx,doc='V'),sharing=dict(scope='page')),
              dict(message='message',answer='same',status='applied',context=self.example.ctx,sharing=dict(scope='page'))]
        settings=dict(scope='document',history=True,notes=False,attachments=False)
        self.assertEqual([t['assistant'] for t in sharing.history(rows,self.example.ctx,settings)],['same'])
        self.assertNotIn('selection',sharing.history(rows,self.example.ctx,settings)[0])
