import unittest, tempfile, sqlite3, csv
from pathlib import Path
from asistente import excluded, can_classify, quantity, proposal_records, parse_rows, class_sequence, class_nav_keys
class Tests(unittest.TestCase):
    def test_exclusion(self):
        for n in ['(NO USAR ESTA CALVE) A','(NO USARE ESTA CLAVE) B','DESCONTINUADO','NO SE USA']:
            self.assertTrue(excluded(n))
            self.assertTrue(can_classify(n,'','NO USAR O DESCONTINUADOS'))
            self.assertFalse(can_classify(n,'','BATERIAS'))
        self.assertTrue(excluded('normal','NO USAR O DESCONTINUADOS'))
        self.assertFalse(excluded('FILTRO DE ACEITE'))
    def test_count(self):
        self.assertEqual(quantity('0'),0)
        self.assertEqual(quantity('7'),7)
        for value in ['','-1','1.5']:
            with self.assertRaises(ValueError):quantity(value)
    def test_proposals(self):
        d={'001':{'name':'NO USAR','line':''},'002':{'name':'BATERIA','line':'GENERAL'}}
        valid=lambda line:line in ('NO USAR O DESCONTINUADOS','BATERIAS')
        def run(s):return proposal_records(parse_rows(s,'\t'),d.get,valid)
        self.assertEqual(run('Clave\tLínea destino\n001\tNO USAR O DESCONTINUADOS\n002\tBATERIAS'),({'001':'NO USAR O DESCONTINUADOS','002':'BATERIAS'},[]))
        for bad in ['001\tBATERIAS','004\tBATERIAS','002\tUNKNOWN','002\tBATERIAS\n002\tBATERIAS']:
            self.assertTrue(run('Clave\tLínea destino\n'+bad)[1])
        self.assertTrue(run('Clave\tNombre\tLínea destino\n002\tincorrecto\tBATERIAS')[1])
    def test_batch_sequence(self):
        r={'key':'CM-D','target':'NO USAR O DESCONTINUADOS'}
        self.assertEqual(class_sequence('search',r), [('key','f3'),('text','CM-D'),('key','enter'),('key','enter'),('key','enter')])
        self.assertEqual(class_sequence('edit',r), [('hotkey','ctrl+m'),('key','enter'),('key','enter'),('key','down')])
        self.assertEqual(class_sequence('edit',r,nav=()), [('hotkey','ctrl+m')])
        self.assertEqual(class_nav_keys('Enter,Enter,↓'),('enter','enter','down'))
        with self.assertRaises(ValueError):class_nav_keys('F11')
        with self.assertRaises(ValueError):class_sequence('line',r)
        self.assertEqual(class_sequence('line',r,focus_approved=True), [('text','NO USAR O DESCONTINUADOS'),('key','enter')])
        for supervised,approved in [(False,False),(False,True),(True,False)]:
            with self.assertRaises(ValueError):class_sequence('save',r,supervised,approved)
        self.assertEqual(class_sequence('save',r,True,True),[('key','f11')])
        self.assertNotIn(('key','f12'),class_sequence('search',r)+class_sequence('edit',r)+class_sequence('save',r,True,True))
    def test_continuous(self):
        r={'key':'CM-D','target':'NO USAR O DESCONTINUADOS'}
        nav=class_sequence('navigation_only',r)
        full=class_sequence('continuous',r)
        self.assertEqual(nav,class_sequence('search',r)+class_sequence('edit',r))
        self.assertEqual(full,nav+class_sequence('line',r,focus_approved=True))
        self.assertEqual(nav[-1],('key','down'))
        for seq in (nav,full):
            self.assertNotIn(('key','f11'),seq)
            self.assertNotIn(('key','f12'),seq)
        for stage in ('continuous','navigation_only'):
            with self.assertRaises(ValueError):class_sequence(stage,r,supervised=True)
            with self.assertRaises(ValueError):class_sequence(stage,r,nav=())
    def test_continuous_run_no_intermediate_dialogs(self):
        from asistente import Assistant
        from unittest.mock import MagicMock, patch
        for stage in ('continuous','navigation_only'):
            a=Assistant.__new__(Assistant)
            r={'key':'CM-D','name':'NO USAR','line':'GENERAL','target':'NO USAR O DESCONTINUADOS'}
            a.batch_rows=[r];a.batch_index=0;a.batch_hwnd=None;a.batch_supervised=False;a.batch_approved=False;a.batch_focus_approved=False;a.batch_nav=('enter','enter','down');a.delay=0
            for method in ('get','valid_line','remote_window','batch_state','batch_finish','send_text','keys_send','check_remote','batch_schedule','mark_class'):
                setattr(a,method,MagicMock())
            a.get.return_value=r;a.valid_line.return_value=True;a.remote_window.return_value=123;a.pga=MagicMock();a.root=MagicMock()
            with patch('asistente.messagebox.askyesno') as dialog:
                a.batch_run(stage);dialog.assert_not_called()
            a.batch_schedule.assert_not_called();a.mark_class.assert_not_called();a.root.deiconify.assert_not_called()
            a.batch_finish.assert_called_once();self.assertIn('SIN F11',a.batch_finish.call_args.args[0])
            self.assertEqual([c.args[0] for c in a.send_text.call_args_list], ['CM-D']+(['NO USAR O DESCONTINUADOS'] if stage=='continuous' else []))
            self.assertEqual([c.args[0][0] for c in a.keys_send.call_args_list], ['f3','enter','enter','enter','enter','enter','down']+(['enter'] if stage=='continuous' else []))
    def test_native_arrow_packets(self):
        import ctypes
        from asistente import arrow_events, native_arrow
        from unittest.mock import patch
        class FakeUser32:
            def __init__(self): self.packets=[]
            def SendInput(self,n,ptr,size):
                obj=ptr._obj
                self.packets.append((n,size,obj.type,obj.u.ki.wVk,obj.u.ki.wScan,obj.u.ki.dwFlags))
                return 1
        for key,scan in [('down',0x50),('right',0x4D),('up',0x48),('left',0x4B)]:
            self.assertEqual(arrow_events(key),((scan,9),(scan,11)))
            u=FakeUser32()
            with patch('asistente.time.sleep'):native_arrow(key,u)
            size=40 if ctypes.sizeof(ctypes.c_void_p)==8 else 28
            self.assertEqual(u.packets,[(1,size,1,0,scan,9),(1,size,1,0,scan,11)])
        from asistente import Assistant
        from unittest.mock import MagicMock
        a=Assistant.__new__(Assistant);a.pga=MagicMock();a.check_remote=MagicMock();a.delay=0
        with patch('asistente.native_arrow') as arrow,patch('asistente.time.sleep'):
            a.keys_send(['enter','down','right'])
        a.pga.press.assert_called_once_with('enter')
        self.assertEqual([c.args for c in arrow.call_args_list],[('down',),('right',)])
    def test_new_no_usar_variants(self):
        for name in ['BALATA TRAS 565 NO (USAR CLAVE)', 'UN202 CHICOTE (NO SAR ESTA CLAVE)', 'NO USAR ESTA CALVE']:
            self.assertTrue(excluded(name))
            self.assertTrue(can_classify(name,'','NO USAR O DESCONTINUADOS'))
            self.assertFalse(can_classify(name,'','BATERIAS'))
        self.assertFalse(excluded('SENSOR PARA USAR'))
    def test_automatic_sequence(self):
        from asistente import automatic_sequence
        r={'key':'DEMO-001','target':'NO USAR O DESCONTINUADOS'}
        with self.assertRaises(ValueError):automatic_sequence(r)
        self.assertEqual(automatic_sequence(r,authorized=True),class_sequence('continuous',r)+[('key','f11')])
        self.assertNotIn(('key','f12'),automatic_sequence(r,authorized=True))
    def test_automatic_batch_and_abort(self):
        from asistente import Assistant
        from unittest.mock import MagicMock,patch
        for abort in (False,True):
            a=Assistant.__new__(Assistant)
            rows=[dict(key=k,name='NO USAR',line='GENERAL',target='NO USAR O DESCONTINUADOS',cls='') for k in ('DEMO-001','DEMO-002','DEMO-003')]
            a.batch_rows=rows;a.batch_nav=('enter','enter','down');a.batch_auto_authorized=True;a.delay=0
            for method in ('get','valid_line','remote_window','batch_state','batch_finish','send_text','keys_send','check_remote','remote_pause','mark_class'):
                setattr(a,method,MagicMock())
            a.get.side_effect={r['key']:r for r in rows}.get;a.valid_line.return_value=True;a.remote_window.return_value=123;a.pga=MagicMock();a.root=MagicMock()
            if abort:
                def send(v):
                    if v=='DEMO-002':raise RuntimeError('Escape')
                a.send_text.side_effect=send
            with patch('asistente.messagebox.askyesno') as dlg:a.run_automatic_classification();dlg.assert_not_called()
            self.assertEqual([c.args[0][0] for c in a.keys_send.call_args_list].count('f11'),1 if abort else 3)
            self.assertNotIn('f12',[c.args[0][0] for c in a.keys_send.call_args_list])
            self.assertEqual([c.args[0] for c in a.send_text.call_args_list], ['DEMO-001','NO USAR O DESCONTINUADOS','DEMO-002'] if abort else [v for r in rows for v in (r['key'],r['target'])])
            a.mark_class.assert_not_called();a.root.deiconify.assert_not_called();a.batch_finish.assert_called_once()
            self.assertFalse(a.batch_auto_authorized)
            self.assertEqual(sum(c.args[1]=='F11 enviado / verificar' for c in a.batch_state.call_args_list),1 if abort else 3)
            if abort:self.assertIn('Interrumpido / revisar',[c.args[1] for c in a.batch_state.call_args_list])
    def test_batch_confirmation_local_only(self):
        from asistente import Assistant
        from unittest.mock import MagicMock,patch
        a=Assistant.__new__(Assistant);a.db=sqlite3.connect(':memory:');a.db.row_factory=sqlite3.Row
        a.db.executescript("CREATE TABLE catalog(key TEXT,name TEXT,line TEXT,target TEXT,cls TEXT,qty INTEGER); CREATE TABLE log(action TEXT,key TEXT,detail TEXT);")
        a.db.execute("INSERT INTO catalog VALUES('001','NO USAR','GENERAL','NO USAR O DESCONTINUADOS','V2.2 / F11 enviado / verificar',NULL)")
        a.db.execute("INSERT INTO catalog VALUES('002','FILTRO','GENERAL','FILTROS','',8)");a.db.commit()
        a.blocked=MagicMock(return_value=False);a.keys=MagicMock(return_value=['001']);a.valid_line=MagicMock(return_value=True);a.refresh=MagicMock()
        with patch('asistente.messagebox.askyesno',return_value=False):a.confirm_batch_saved()
        self.assertEqual(a.get('001')['line'],'GENERAL')
        with patch('asistente.messagebox.askyesno',return_value=True):a.confirm_batch_saved()
        self.assertEqual(a.get('001')['line'],'NO USAR O DESCONTINUADOS');self.assertEqual(a.get('001')['target'],'');self.assertIsNone(a.get('001')['qty']);self.assertEqual(a.get('002')['qty'],8);self.assertEqual(a.get('002')['line'],'GENERAL')

if __name__=='__main__':unittest.main()
