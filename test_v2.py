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
if __name__=='__main__':unittest.main()
