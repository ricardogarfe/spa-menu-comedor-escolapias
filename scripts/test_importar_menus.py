import datetime as dt
import unittest
import fitz
from importar_menus import compare, discover, dishes, parse_pdf, resolve_grid

class MenuTests(unittest.TestCase):
    def test_discovers_only_official_links_for_month(self):
        html = ('<a href="/men%C3%BA-diciembre-2026.pdf">Diciembre</a>'
                '<a href="/diciembre-2025.pdf">Diciembre</a>'
                '<a href="https://elsewhere.test/diciembre-2026.pdf">Diciembre</a>'
                '<a href="/noviembre-2026.pdf">Noviembre</a>')
        self.assertEqual(len(discover(html, dt.date(2026,12,1))), 1)

    def test_does_not_merge_side_with_main(self):
        self.assertEqual(dishes(['Merluza al horno', 'Zanahoria salteada', 'Fruta']),
                         ['Merluza al horno', 'Zanahoria salteada', 'Fruta'])
        self.assertEqual(dishes(['Ensalada de lechuga y', 'remolacha', 'Fruta']),
                         ['Ensalada de lechuga y remolacha', 'Fruta'])

    def test_assigns_date_and_view_type_from_calendar_not_title_link(self):
        centers = [100,200,300,400,500]
        box = lambda x,y: (x-10,y,x+10,y+8)
        lines = [(box(300,10),'MENÚ SIN GLUTEN'),(box(300,25),'Diciembre 2026')]
        lines += [(box(x,40),s) for x,s in zip(centers,'LUNES MARTES MIÉRCOLES JUEVES VIERNES'.split())]
        lines += [(box(x,50),s) for x,s in zip(centers,['30','1','2','3','4'])]
        lines += [(box(200,62),'Arroz'),(box(200,72),'Fruta'),(box(300,72),'FESTIVO')]
        kind, entries, warnings = resolve_grid(lines, dt.date(2026,12,1))
        self.assertEqual(kind,'celiaco')
        self.assertEqual([(e['date'],e['is_holiday']) for e in entries],
                         [('2026-12-01',False),('2026-12-02',True)])
        self.assertEqual(len(warnings),2)
        with self.assertRaises(ValueError):
            resolve_grid(lines, dt.date(2027,1,1))

    def test_calendar_month_starting_sunday_and_last_monday(self):
        centers = [100,200,300,400,500]
        box = lambda x,y: (x-10,y,x+10,y+8)
        lines = [(box(300,10),'MENÚ BASAL'),(box(300,25),'Noviembre 2026')]
        lines += [(box(x,40),s) for x,s in zip(centers,'LUNES MARTES MIÉRCOLES JUEVES VIERNES'.split())]
        for week in range(5):
            for col in range(1 if week==4 else 5):
                x,y = centers[col],50+week*45
                lines += [(box(x,y),str(2+week*7+col)),(box(x,y+12),'Arroz'),(box(x,y+22),'Fruta')]
        kind, entries, warnings = resolve_grid(lines, dt.date(2026,11,1))
        self.assertEqual(len(entries),21)
        self.assertEqual(entries[0]['date'],'2026-11-02')
        self.assertEqual(entries[-1]['date'],'2026-11-30')
        self.assertEqual(warnings,[])

    def test_rejects_unexpected_content_on_a_second_page(self):
        with fitz.open() as pdf:
            pdf.new_page()
            pdf.new_page().insert_text((72,250),"Un segundo calendario")
            with self.assertRaisesRegex(ValueError,"adicional"):
                parse_pdf(pdf.tobytes(),dt.date(2026,11,1),'texto','spa')

    def test_compares_segmentation_without_excusing_menu_type(self):
        new = dict(date='2026-12-01',menu_type='celiaco',menu_id='new',
                   is_holiday=False,holiday_description=None,items=['A','B'])
        old = dict(new,menu_type='celiaco_sin_legumbres',menu_id='old',items=['A B'])
        r = compare([new],[old])
        self.assertEqual(r['texto_coincide'],['new'])
        self.assertEqual(r['segmentacion_distinta'],['new'])
        self.assertEqual(r['tipo_distinto'],['new'])

if __name__ == '__main__':
    unittest.main()
