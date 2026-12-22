from django.test import TestCase
from django.core.files.uploadedfile import SimpleUploadedFile
from unittest.mock import patch
import io
import pandas as pd

from .models import Category, Part, Vehicle
from .application_importer import import_application_file
from .xml_importer import import_parts_file


class VehicleSearchTests(TestCase):
    def test_home_search_finds_vehicle_by_model(self):
        Vehicle.objects.create(
            brand='Volkswagen',
            model='Voyage 1.6 MSI',
            version='Voyage 1.6 MSI Flex',
            year=2020,
            fuel='Flex',
        )

        response = self.client.get('/', {'q': 'voyage 2020'}, HTTP_HOST='127.0.0.1')

        self.assertContains(response, 'Voyage 1.6 MSI')


class PartCategoryFilterTests(TestCase):
    def test_part_list_filters_by_category(self):
        Category.objects.create(name='Filtro de ar', slug='filtro_ar')
        Category.objects.create(name='Pastilha de freio', slug='pastilha_freio')
        Part.objects.create(category='filtro_ar', name='Filtro de ar', code='FAP123')
        Part.objects.create(category='pastilha_freio', name='Pastilha', code='PD60')

        session = self.client.session
        session['staff_unlocked'] = True
        session.save()
        response = self.client.get('/painel/pecas/', {'category': 'filtro_ar'}, HTTP_HOST='127.0.0.1')

        self.assertContains(response, 'FAP123')
        self.assertNotContains(response, 'PD60')

    def test_dashboard_and_category_list_render_category_search_links(self):
        cat = Category.objects.create(name='Bieleta', slug='bieleta')
        Part.objects.create(category='bieleta', name='Bieleta Dianteira', code='BLT10')

        session = self.client.session
        session['staff_unlocked'] = True
        session.save()

        # Dashboard check
        dash_res = self.client.get('/painel/', HTTP_HOST='127.0.0.1')
        self.assertContains(dash_res, '/painel/pecas/?category=bieleta')

        # Category list check
        cat_list_res = self.client.get('/painel/categorias/', HTTP_HOST='127.0.0.1')
        self.assertContains(cat_list_res, '/painel/pecas/?category=bieleta')

    def test_part_list_filters_by_category_name_or_slug(self):
        Category.objects.create(name='Oleo do motor', slug='oleo')
        Part.objects.create(category='Oleo do motor', name='Oleo 5W30', code='OIL5W30')

        session = self.client.session
        session['staff_unlocked'] = True
        session.save()

        # Filter by slug 'oleo'
        response_slug = self.client.get('/painel/pecas/', {'category': 'oleo'}, HTTP_HOST='127.0.0.1')
        self.assertContains(response_slug, 'OIL5W30')

        # Filter by name 'Oleo do motor'
        response_name = self.client.get('/painel/pecas/', {'category': 'Oleo do motor'}, HTTP_HOST='127.0.0.1')
        self.assertContains(response_name, 'OIL5W30')


class StaffDashboardCompatibilitySummaryTests(TestCase):
    def test_dashboard_shows_vehicle_counts_by_linked_parts(self):
        without_parts = Vehicle.objects.create(brand='Fiat', model='Uno', version='Mille', year=2010)
        under_limit = Vehicle.objects.create(brand='Ford', model='Ka', version='SE', year=2018)
        over_limit = Vehicle.objects.create(brand='Honda', model='Civic', version='EX', year=2020)

        first_part = Part.objects.create(category='outro', name='Filtro', code='UNDER-1')
        first_part.compatible_vehicles.add(under_limit)
        for index in range(51):
            part = Part.objects.create(category='outro', name=f'Peça {index}', code=f'OVER-{index}')
            part.compatible_vehicles.add(over_limit)

        session = self.client.session
        session['staff_unlocked'] = True
        session.save()
        response = self.client.get('/painel/', HTTP_HOST='127.0.0.1')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['vehicles_without_parts'], 1)
        self.assertEqual(response.context['vehicles_with_less_than_50_parts'], 2)
        self.assertEqual(response.context['vehicles_with_more_than_50_parts'], 1)


class BulkCompatibilityTests(TestCase):
    def test_bulk_compatibility_links_part_to_matching_vehicles(self):
        part = Part.objects.create(category='outro', name='Filtro de oleo', code='PSL560')
        voyage = Vehicle.objects.create(
            brand='Volkswagen',
            model='Voyage 1.6',
            version='Voyage 1.6 Flex',
            year=2020,
        )
        Vehicle.objects.create(
            brand='Chevrolet',
            model='Onix',
            version='Onix LT',
            year=2020,
        )
        session = self.client.session
        session['staff_unlocked'] = True
        session.save()

        response = self.client.post(
            '/painel/compatibilidades/lote/',
            {'part': part.pk, 'queries': 'Voyage 2020', 'action': 'apply'},
            HTTP_HOST='127.0.0.1',
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(voyage, part.compatible_vehicles.all())


class XmlImportTests(TestCase):
    def test_nfe_product_description_with_packaging_dash_keeps_full_name(self):
        xml = b'''<?xml version="1.0" encoding="UTF-8"?>
<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">
  <NFe>
    <infNFe>
      <det nItem="1">
        <prod>
          <cProd>01040101210</cProd>
          <cEAN>17908539000426</cEAN>
          <xProd>RALOY ULTRA SYNTH SAE 5W40 API SN - 24/1</xProd>
          <NCM>27101932</NCM>
          <uCom>LT</uCom>
          <qCom>24.0000</qCom>
          <vUnCom>35.90</vUnCom>
          <vProd>861.60</vProd>
        </prod>
      </det>
    </infNFe>
  </NFe>
</nfeProc>'''
        uploaded = SimpleUploadedFile('nova_empresa.xml', xml, content_type='application/xml')

        result = import_parts_file(uploaded)

        self.assertEqual(result.created, 1)
        part = Part.objects.get(code='01040101210')
        self.assertEqual(part.name, 'RALOY ULTRA SYNTH SAE 5W40 API SN - 24/1')
        self.assertEqual(part.category, 'oleo')
        self.assertEqual(part.barcode, '17908539000426')
        self.assertEqual(str(part.last_purchase_quantity), '24.0000')
        self.assertEqual(str(part.last_purchase_unit_price), '35.9000')
        self.assertEqual(str(part.last_purchase_total), '861.60')

    def test_nfe_pasted_from_browser_message_is_accepted(self):
        xml = b'''This XML file does not appear to have any style information associated with it.
<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">
  <NFe>
    <infNFe>
      <det nItem="1">
        <prod>
          <cProd>01040101250</cProd>
          <xProd>RALOY SYNTH PLUS SAE 0W20 API SP - 24/1</xProd>
          <NCM>27101932</NCM>
          <uCom>LT</uCom>
          <qCom>12.0000</qCom>
          <vUnCom>37.83</vUnCom>
          <vProd>453.96</vProd>
        </prod>
      </det>
    </infNFe>
  </NFe>
</nfeProc>'''
        uploaded = SimpleUploadedFile('copiado_do_navegador.xml', xml, content_type='application/xml')

        result = import_parts_file(uploaded)

        self.assertEqual(result.created, 1)
        self.assertFalse(result.errors)
        self.assertTrue(Part.objects.filter(code='01040101250').exists())


class PdfApplicationImportTests(TestCase):
    def test_pdf_table_preview_links_part_to_matching_vehicle(self):
        part = Part.objects.create(category='outro', name='Filtro de oleo', code='PSL560')
        Vehicle.objects.create(
            brand='Volkswagen',
            model='Voyage',
            version='Voyage 1.6 Flex',
            year=2020,
            engine='1.6',
        )
        uploaded = SimpleUploadedFile('aplicacao.pdf', b'%PDF fake', content_type='application/pdf')
        pdf_text = 'Codigo | Marca | Modelo | Motor | Ano\nPSL560 | Volkswagen | Voyage | 1.6 | 2020'

        with patch('catalog.application_importer.extract_pdf_text', return_value=pdf_text):
            result = import_application_file(uploaded)

        self.assertEqual(result.rows, 1)
        self.assertEqual(result.skipped, 0)
        self.assertEqual(result.preview[0]['part'], str(part))
        self.assertEqual(result.preview[0]['vehicle_count'], 1)

    def test_pdf_key_value_line_can_be_applied(self):
        part = Part.objects.create(category='outro', name='Pastilha', code='PD60')
        vehicle = Vehicle.objects.create(
            brand='Fiat',
            model='Palio',
            version='Palio Fire',
            year=2015,
        )
        uploaded = SimpleUploadedFile('aplicacao.pdf', b'%PDF fake', content_type='application/pdf')
        pdf_text = 'Peca: PD60 Marca: Fiat Modelo: Palio Ano: 2015'

        with patch('catalog.application_importer.extract_pdf_text', return_value=pdf_text):
            result = import_application_file(uploaded, apply=True)

        self.assertEqual(result.rows, 1)
        self.assertEqual(result.linked, 1)
        self.assertIn(vehicle, part.compatible_vehicles.all())


class ExcelApplicationImportTests(TestCase):
    def test_excel_with_headers(self):
        part = Part.objects.create(category='outro', name='Filtro de oleo', code='PSL560')
        vehicle = Vehicle.objects.create(
            brand='Volkswagen',
            model='Voyage',
            version='Voyage 1.6 Flex',
            year=2020,
            engine='1.6',
        )
        
        df = pd.DataFrame([
            ['codigo', 'marca', 'modelo', 'motor', 'ano'],
            ['PSL560', 'Volkswagen', 'Voyage', '1.6', '2020']
        ])
        
        out = io.BytesIO()
        df.to_excel(out, index=False, header=False)
        out.seek(0)
        
        uploaded = SimpleUploadedFile('aplicacao.xlsx', out.read(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        
        result = import_application_file(uploaded, apply=True)
        self.assertEqual(result.rows, 1)
        self.assertEqual(result.linked, 1)
        self.assertIn(vehicle, part.compatible_vehicles.all())

    def test_excel_without_headers_positional(self):
        part = Part.objects.create(category='outro', name='Filtro de oleo', code='PSL560')
        vehicle = Vehicle.objects.create(
            brand='Fiat',
            model='Fiorino',
            version='147',
            year=1985,
            engine='1.3 8V',
            fuel='Gasolina'
        )
        
        df = pd.DataFrame([
            ['Filtros Tecfil - Lista de Aplicações', '', '', '', '', '', '', '', ''],
            ['Fiat', 'Fiorino', '1.3 8V', 1980, 1988, '147', 'Gasolina', 'W', 'PSL560']
        ])
        
        out = io.BytesIO()
        df.to_excel(out, index=False, header=False)
        out.seek(0)
        
        uploaded = SimpleUploadedFile('aplicacao.xlsx', out.read(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        
        result = import_application_file(uploaded, apply=True)
        self.assertEqual(result.rows, 1)
        self.assertEqual(result.linked, 1)
        self.assertIn(vehicle, part.compatible_vehicles.all())

    def test_excel_with_empty_cells_handles_nan_properly(self):
        part = Part.objects.create(category='outro', name='Filtro de oleo', code='PSL560')
        vehicle = Vehicle.objects.create(
            brand='Fiat',
            model='Marea',
            version='',
            year=2000,
            engine='1.8',
        )
        
        df = pd.DataFrame([
            ['codigo', 'marca', 'modelo', 'versao', 'motor', 'ano'],
            ['PSL560', 'Fiat', 'Marea', None, '1.8', 2000]
        ])
        
        out = io.BytesIO()
        df.to_excel(out, index=False, header=False)
        out.seek(0)
        
        uploaded = SimpleUploadedFile('aplicacao_empty.xlsx', out.read(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        
        result = import_application_file(uploaded, apply=True)
        self.assertEqual(result.rows, 1)
        self.assertEqual(result.linked, 1)
        self.assertIn(vehicle, part.compatible_vehicles.all())


class AdvancedFilterSearchTests(TestCase):
    def setUp(self):
        Vehicle.objects.create(
            brand='Fiat',
            model='Palio',
            version='ELX',
            year=2010,
            engine='1.0',
            fuel='Flex',
        )
        Vehicle.objects.create(
            brand='Volkswagen',
            model='Voyage',
            version='Comfortline',
            year=2020,
            engine='1.6',
            fuel='Flex',
        )

    def test_filter_by_brand(self):
        response = self.client.get('/', {'filter_brand': 'Fiat'})
        self.assertContains(response, 'ELX')
        self.assertNotContains(response, 'Comfortline')

    def test_filter_by_multiple_fields(self):
        response = self.client.get('/', {
            'filter_brand': 'Fiat',
            'filter_year': '2010',
            'filter_engine': '1.0',
            'filter_fuel': 'Flex',
        })
        self.assertContains(response, 'ELX')
        self.assertNotContains(response, 'Comfortline')

    def test_filter_no_results(self):
        response = self.client.get('/', {
            'filter_brand': 'Fiat',
            'filter_year': '2020',
        })
        self.assertContains(response, 'Nenhum veículo encontrado com os filtros selecionados.')
