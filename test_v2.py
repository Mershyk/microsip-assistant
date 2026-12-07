import unittest, tempfile, sqlite3, csv
from pathlib import Path
from asistente import excluded, can_classify, quantity, proposal_records, parse_rows, class_sequence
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
        self.assertEqual(class_sequence('edit',r), [('hotkey','ctrl+m'),('key','enter'),('key','enter'),('key','down'),('text','NO USAR O DESCONTINUADOS'),('key','enter')])
        for supervised,approved in [(False,False),(False,True),(True,False)]:
            with self.assertRaises(ValueError):class_sequence('save',r,supervised,approved)
        self.assertEqual(class_sequence('save',r,True,True),[('key','f11')])
        self.assertNotIn(('key','f12'),class_sequence('search',r)+class_sequence('edit',r)+class_sequence('save',r,True,True))
if __name__=='__main__':unittest.main()
