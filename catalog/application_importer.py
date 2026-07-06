import re
import unicodedata
from dataclasses import dataclass
import pandas as pd
import numpy as np

from django.db.models import Q
from openpyxl import load_workbook

from .models import Part
from .services import search_vehicles_queryset


@dataclass
class ApplicationImportResult:
    files: int = 0
    rows: int = 0
    linked: int = 0
    already_linked: int = 0
    skipped: int = 0
    errors: list[str] = None
    preview: list[dict] = None

    def __post_init__(self):
        self.errors = self.errors or []
        self.preview = self.preview or []


PART_HEADERS = {'codigo', 'cod', 'referencia', 'ref', 'sku', 'produto', 'peca', 'codigo peca', 'codigo produto', 'ref peca'}
BRAND_HEADERS = {'marca veiculo', 'montadora', 'fabricante veiculo', 'fabricante', 'marca'}
MODEL_HEADERS = {'modelo', 'veiculo', 'carro', 'aplicacao'}
VERSION_HEADERS = {'versao', 'descricao veiculo', 'descricao modelo', 'descricao'}
YEAR_HEADERS = {'ano', 'anos', 'ano modelo'}
YEAR_START_HEADERS = {'ano inicial', 'inicio', 'de', 'ano de', 'ano ini'}
YEAR_END_HEADERS = {'ano final', 'fim', 'ate', 'ano ate', 'ano fim'}
ENGINE_HEADERS = {'motor', 'motorizacao', 'cilindrada'}
IGNORED_HEADERS = {'linha', 'tipo', 'combustivel', 'obs', 'observacao', 'observacoes'}
APPLY_MARKS = {'x', 'sim', 's', 'ok', 'aplica', 'aplicavel', '1'}
PDF_COLUMN_SPLIT_RE = re.compile(r'\s*\|\s*|\t+|\s{2,}|;')
PDF_KEY_VALUE_RE = re.compile(r'([^:]+):\s*([^:]+?)(?=\s+[A-Za-zÀ-ÿ][^:]{1,30}:|$)')
PDF_FIELD_ALIASES = {
    'part': PART_HEADERS | {'codigo produto', 'produto'},
    'brand': BRAND_HEADERS,
    'model': MODEL_HEADERS,
    'version': VERSION_HEADERS,
    'year': YEAR_HEADERS,
    'year_start': YEAR_START_HEADERS,
    'year_end': YEAR_END_HEADERS,
    'engine': ENGINE_HEADERS,
}
PDF_CANONICAL_HEADERS = {
    'part': 'codigo',
    'brand': 'marca',
    'model': 'modelo',
    'version': 'versao',
    'year': 'ano',
    'year_start': 'ano inicial',
    'year_end': 'ano final',
    'engine': 'motor',
}


def import_application_file(uploaded_file, apply=False, max_preview=40):
    filename = (getattr(uploaded_file, 'name', '') or '').lower()
    result = ApplicationImportResult(files=1)
    if filename.endswith('.pdf'):
        import_application_pdf(uploaded_file, result, apply, max_preview)
        return result

    if not filename.endswith(('.xlsx', '.xlsm')):
        result.errors.append('Formato nao suportado. Envie PDF, XLSX ou XLSM.')
        result.skipped += 1
        return result

    try:
        xls = pd.ExcelFile(uploaded_file)
        for sheet_name in xls.sheet_names:
            df = pd.read_excel(xls, sheet_name=sheet_name, header=None)
            if df.empty:
                continue

            rows_sample = df.iloc[:20].values.tolist()
            cleaned_sample = [
                [str(val).strip() if pd.notna(val) else '' for val in row]
                for row in rows_sample
            ]
            header_index = find_header_index(cleaned_sample)

            if header_index is not None:
                headers = [normalize_header(str(val)) if pd.notna(val) else '' for val in df.iloc[header_index]]
                mapping = map_headers(headers)

                df_data = df.iloc[header_index + 1:].copy()
                df_data.columns = headers

                # ffill usa o nome de coluna real do mapeamento (ex: 'filtrar montadora')
                brand_col = mapping.get('brand')
                model_col = mapping.get('model')
                if brand_col and brand_col in df_data.columns:
                    df_data[brand_col] = df_data[brand_col].replace(r'^\s*$', np.nan, regex=True).ffill()
                if model_col and model_col in df_data.columns:
                    df_data[model_col] = df_data[model_col].replace(r'^\s*$', np.nan, regex=True).ffill()

                for _, row in df_data.iterrows():
                    row_data = {
                        col: normalize_cell(val)
                        for col, val in row.items()
                        if col
                    }
                    process_row(row_data, mapping, result, apply, max_preview)
            else:
                dummy_headers = [
                    'brand' if i == 0 else
                    'model' if i == 1 else
                    'engine' if i == 2 else
                    'year_start' if i == 3 else
                    'year_end' if i == 4 else
                    'version' if i == 5 else
                    'fuel' if i == 6 else
                    f'part_col_{i}' if i >= 8 else ''
                    for i in range(df.shape[1])
                ]
                
                mapping = {
                    'brand': 'brand',
                    'model': 'model',
                    'version': 'version',
                    'engine': 'engine',
                    'year': '',
                    'year_start': 'year_start',
                    'year_end': 'year_end',
                    'fuel': 'fuel',
                    'part': '',
                    'part_columns': [f'part_col_{i}' for i in range(df.shape[1]) if i >= 8],
                }

                df_data = df.copy()
                df_data.columns = dummy_headers

                df_data['brand'] = df_data['brand'].replace(r'^\s*$', np.nan, regex=True).ffill()
                df_data['model'] = df_data['model'].replace(r'^\s*$', np.nan, regex=True).ffill()

                for _, row in df_data.iterrows():
                    brand_val = str(row['brand']).strip() if pd.notna(row['brand']) else ''
                    model_val = str(row['model']).strip() if pd.notna(row['model']) else ''
                    
                    if not brand_val or brand_val.lower() in ('nan', ''):
                        continue
                    if not model_val or model_val.lower() in ('nan', ''):
                        continue
                    if 'lista de' in brand_val.lower() or 'filtros' in brand_val.lower() or 'filtrar' in brand_val.lower():
                        continue

                    row_data = {}
                    for col in dummy_headers:
                        if col:
                            val = row[col]
                            row_data[col] = normalize_cell(val) if pd.notna(val) else ''
                    process_row(row_data, mapping, result, apply, max_preview)
    except Exception as e:
        result.errors.append(f'Erro no processamento com Pandas: {e}')
        result.skipped += 1

    return result


def import_application_pdf(uploaded_file, result, apply=False, max_preview=40):
    try:
        text = extract_pdf_text(uploaded_file)
    except ImportError:
        result.errors.append('Leitura de PDF indisponivel. Instale as dependencias com: python -m pip install -r requirements.txt')
        result.skipped += 1
        return
    except Exception as error:
        result.errors.append(f'Nao foi possivel ler o PDF: {error}')
        result.skipped += 1
        return

    rows = rows_from_pdf_text(text)
    if not rows:
        result.errors.append('Nenhuma tabela de aplicacao reconhecida no PDF. Se ele for imagem escaneada, sera necessario OCR ou a planilha original.')
        result.skipped += 1
        return

    for row_data, mapping in rows:
        process_row(row_data, mapping, result, apply, max_preview)


def extract_pdf_text(uploaded_file):
    try:
        from pypdf import PdfReader
    except ImportError:
        from PyPDF2 import PdfReader

    if hasattr(uploaded_file, 'seek'):
        uploaded_file.seek(0)

    reader = PdfReader(uploaded_file)
    return '\n'.join(page.extract_text() or '' for page in reader.pages)


def rows_from_pdf_text(text):
    lines = [normalize_pdf_line(line) for line in text.splitlines()]
    lines = [line for line in lines if line]
    return rows_from_pdf_table(lines) or rows_from_pdf_key_values(lines)


def rows_from_pdf_table(lines):
    split_rows = [split_pdf_columns(line) for line in lines]
    header_index = find_header_index(split_rows)
    if header_index is None:
        return []

    headers = [normalize_header(value) for value in split_rows[header_index]]
    mapping = map_headers(headers)

    data_rows = split_rows[header_index + 1:]
    padded_rows = []
    for r in data_rows:
        if len([col for col in r if col]) < 2:
            continue
        row_padded = r + [''] * (len(headers) - len(r))
        padded_rows.append(row_padded[:len(headers)])

    if not padded_rows:
        return []

    df = pd.DataFrame(padded_rows, columns=headers)

    for col in df.columns:
        df[col] = df[col].apply(normalize_cell)

    rows = []
    for _, row in df.iterrows():
        row_data = {col: val for col, val in row.items() if col}
        rows.append((row_data, mapping))
    return rows


def rows_from_pdf_key_values(lines):
    parsed_dicts = []
    for line in lines:
        row = parse_pdf_key_value_line(line)
        if row:
            parsed_dicts.append(row)
            
    if not parsed_dicts:
        return []
        
    df = pd.DataFrame(parsed_dicts)
    df = df.fillna('')
    for col in df.columns:
        df[col] = df[col].apply(normalize_cell)
        
    rows = []
    for _, row in df.iterrows():
        row_dict = row.to_dict()
        headers = list(row_dict.keys())
        rows.append((row_dict, map_headers(headers)))
    return rows


def parse_pdf_key_value_line(line):
    row = {}
    for raw_key, raw_value in PDF_KEY_VALUE_RE.findall(line):
        key = normalize_pdf_field(raw_key)
        if key and raw_value.strip():
            row[key] = raw_value.strip()
    return row if row and get_part_codes_from_row(row, map_headers(list(row))) else {}


def normalize_pdf_field(value):
    header = normalize_header(value)
    for canonical, aliases in PDF_FIELD_ALIASES.items():
        if header in {normalize_header(alias) for alias in aliases}:
            return PDF_CANONICAL_HEADERS[canonical]
    return header


def split_pdf_columns(line):
    columns = [column.strip() for column in PDF_COLUMN_SPLIT_RE.split(line)]
    return [column for column in columns if column]


def normalize_pdf_line(line):
    return ' '.join((line or '').replace('\xa0', ' ').split())


def header_contains_candidate(normalized_header, candidates):
    """Retorna True se o header normalizado bate com qualquer candidato (exato ou por contencao)."""
    normalized_candidates = {normalize_header(c) for c in candidates}
    if normalized_header in normalized_candidates:
        return True
    return any(cand in normalized_header for cand in normalized_candidates if len(cand) > 3)


def find_header_index(rows):
    all_vehicle_candidates = MODEL_HEADERS | BRAND_HEADERS
    for index, row in enumerate(rows[:20]):
        normalized = [normalize_header(value) for value in row if value]
        has_vehicle_columns = any(
            header_contains_candidate(h, all_vehicle_candidates) for h in normalized
        )
        has_application_columns = (
            any(header_contains_candidate(h, PART_HEADERS) for h in normalized)
            or len(normalized) >= 5
        )
        if has_vehicle_columns and has_application_columns:
            return index
    return None


def map_headers(headers):
    mapped_headers = {
        first_matching_header(headers, PART_HEADERS),
        first_matching_header(headers, BRAND_HEADERS),
        first_matching_header(headers, MODEL_HEADERS),
        first_matching_header(headers, VERSION_HEADERS),
        first_matching_header(headers, YEAR_HEADERS),
        first_matching_header(headers, YEAR_START_HEADERS),
        first_matching_header(headers, YEAR_END_HEADERS),
        first_matching_header(headers, ENGINE_HEADERS),
    }
    mapped_headers.discard('')
    ignored_headers = {normalize_header(header) for header in IGNORED_HEADERS}
    return {
        'part': first_matching_header(headers, PART_HEADERS),
        'brand': first_matching_header(headers, BRAND_HEADERS),
        'model': first_matching_header(headers, MODEL_HEADERS),
        'version': first_matching_header(headers, VERSION_HEADERS),
        'year': first_matching_header(headers, YEAR_HEADERS),
        'year_start': first_matching_header(headers, YEAR_START_HEADERS),
        'year_end': first_matching_header(headers, YEAR_END_HEADERS),
        'engine': first_matching_header(headers, ENGINE_HEADERS),
        'part_columns': [
            header
            for header in headers
            if header and header not in mapped_headers and header not in ignored_headers
        ],
    }


def process_row(row, mapping, result, apply, max_preview):
    part_codes = get_part_codes_from_row(row, mapping)
    if not part_codes:
        result.skipped += 1
        return

    parts = find_parts(part_codes)
    if not parts:
        result.skipped += 1
        result.errors.append(f'Peca nao encontrada: {", ".join(part_codes[:6])}')
        return

    query = build_vehicle_query(row, mapping)
    if not query:
        result.skipped += 1
        return

    vehicles = list(find_vehicles(row, mapping, query)[:300])
    result.rows += 1
    if not vehicles:
        result.skipped += 1
        result.errors.append(f'Nenhum modelo encontrado para: {query}')
        return

    new_vehicles_count = 0
    already_linked_count = 0
    preview_new_vehicles = []
    preview_existing_vehicles = []

    for part in parts:
        existing_ids = set(part.compatible_vehicles.filter(id__in=[v.id for v in vehicles]).values_list('id', flat=True))
        new_vehicles = [v for v in vehicles if v.id not in existing_ids]
        existing_vehicles = [v for v in vehicles if v.id in existing_ids]

        if apply:
            if new_vehicles:
                part.compatible_vehicles.add(*new_vehicles)
            result.linked += len(new_vehicles)
        else:
            result.linked += len(new_vehicles)

        result.already_linked += len(existing_vehicles)
        new_vehicles_count += len(new_vehicles)
        already_linked_count += len(existing_vehicles)

        for nv in new_vehicles:
            if nv not in preview_new_vehicles:
                preview_new_vehicles.append(nv)
        for ev in existing_vehicles:
            if ev not in preview_existing_vehicles:
                preview_existing_vehicles.append(ev)

    if len(result.preview) < max_preview:
        result.preview.append(
            {
                'part': ', '.join(str(part) for part in parts),
                'query': query,
                'vehicles': vehicles[:6],
                'vehicle_count': len(vehicles),
                'new_vehicles': preview_new_vehicles[:6],
                'existing_vehicles': preview_existing_vehicles[:6],
                'new_count': new_vehicles_count,
                'existing_count': already_linked_count,
            }
        )


def get_part_codes_from_row(row, mapping):
    codes = []
    if mapping['part']:
        codes.extend(split_codes(row.get(mapping['part'], '')))

    for header in mapping['part_columns']:
        value = row.get(header, '')
        if not value:
            continue

        if normalize_header(value) in APPLY_MARKS:
            codes.extend(split_codes(header))
        else:
            codes.extend(split_codes(value))

    return dedupe_preserving_order(codes)


def find_parts(part_codes):
    tokens = part_codes if isinstance(part_codes, list) else split_codes(part_codes)
    query = Q()
    for token in tokens:
        query |= Q(code__iexact=token) | Q(barcode__iexact=token) | Q(notes__icontains=token)
    return list(Part.objects.filter(query)) if query else []


def split_codes(value):
    tokens = []
    for token in re.split(r'[,;/\n\r]+', str(value)):
        token = token.strip().upper()
        if token and normalize_header(token) not in APPLY_MARKS:
            tokens.append(token)
    return tokens


def build_vehicle_query(row, mapping):
    pieces = []
    for key in ('brand', 'model', 'version', 'engine'):
        header = mapping.get(key)
        if header and row.get(header):
            pieces.append(row[header])

    year_start, year_end = get_year_range(row, mapping)
    if year_start and year_start == year_end:
        pieces.append(str(year_start))
    return ' '.join(pieces).strip()


def find_vehicles(row, mapping, query):
    vehicles = search_vehicles_queryset(query)
    year_start, year_end = get_year_range(row, mapping)
    if year_start and year_end:
        ranged = vehicles.filter(Q(year__gte=year_start, year__lte=year_end) | Q(year=0))
        if ranged.exists():
            return ranged
    return vehicles


def get_year_range(row, mapping):
    year_start = parse_year(row.get(mapping['year_start'], '')) if mapping.get('year_start') else None
    year_end = parse_year(row.get(mapping['year_end'], '')) if mapping.get('year_end') else None

    if mapping.get('year') and row.get(mapping['year']):
        years = [int(match) for match in re.findall(r'(?:19|20)\d{2}', row[mapping['year']])]
        if years:
            year_start = year_start or min(years)
            year_end = year_end or max(years)

    if year_start and not year_end:
        year_end = year_start
    if year_end and not year_start:
        year_start = year_end
    return year_start, year_end


def parse_year(value):
    match = re.search(r'(?:19|20)\d{2}', str(value))
    return int(match.group(0)) if match else None


def first_matching_header(headers, candidates):
    normalized_candidates = {normalize_header(candidate) for candidate in candidates}
    # 1. correspondencia exata
    for header in headers:
        if header in normalized_candidates:
            return header
    # 2. correspondencia por contencao (ex: 'filtrar montadora' contem 'montadora')
    for header in headers:
        if any(cand in header for cand in normalized_candidates if len(cand) > 3):
            return header
    return ''


def dedupe_preserving_order(values):
    seen = set()
    deduped = []
    for value in values:
        if value not in seen:
            seen.add(value)
            deduped.append(value)
    return deduped


def normalize_cell(value):
    if pd.isna(value):
        return ''
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def normalize_header(value):
    value = normalize_cell(value).lower()
    value = unicodedata.normalize('NFKD', value)
    value = ''.join(char for char in value if not unicodedata.combining(char))
    return ' '.join(value.replace('_', ' ').split())
