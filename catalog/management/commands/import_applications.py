import os
from django.core.management.base import BaseCommand
from django.conf import settings
from catalog.application_importer import import_application_file


class Command(BaseCommand):
    help = 'Importa compatibilidades/aplicacoes de pecas a partir de PDF/XLSX na pasta aplicacoes da raiz'

    def add_arguments(self, parser):
        parser.add_argument(
            '--apply',
            action='store_true',
            help='Aplica os vinculos de compatibilidade no banco de dados. Sem esta flag, apenas faz a pre-visualizacao.',
        )
        parser.add_argument(
            '--max-preview',
            type=int,
            default=40,
            help='Numero maximo de linhas a serem exibidas na pre-visualizacao.',
        )
        parser.add_argument(
            '--file',
            type=str,
            default=None,
            help='Nome do arquivo especifico na pasta aplicacoes a ser importado. Se nao informado, importa todos.',
        )

    def handle(self, *args, **options):
        apply = options['apply']
        max_preview = options['max_preview']
        specific_file = options['file']
        
        dir_path = os.path.join(settings.BASE_DIR, 'aplicações')
        if not os.path.exists(dir_path):
            self.stderr.write(self.style.ERROR(f"Diretorio '{dir_path}' nao encontrado na raiz do projeto."))
            return

        if specific_file:
            file_path = os.path.join(dir_path, specific_file)
            if not os.path.exists(file_path):
                self.stderr.write(self.style.ERROR(f"Arquivo '{specific_file}' nao encontrado no diretorio '{dir_path}'."))
                return
            files = [specific_file]
        else:
            files = [
                f for f in os.listdir(dir_path)
                if f.lower().endswith(('.pdf', '.xlsx', '.xlsm'))
            ]

        if not files:
            self.stdout.write(self.style.WARNING(f"Nenhum arquivo PDF, XLSX ou XLSM encontrado em '{dir_path}'."))
            return

        self.stdout.write(self.style.SUCCESS(f"Encontrado(s) {len(files)} arquivo(s) para processar."))

        for filename in files:
            file_path = os.path.join(dir_path, filename)
            self.stdout.write(f"\nProcessando arquivo: {filename} ...")
            
            with open(file_path, 'rb') as f:
                result = import_application_file(f, apply=apply, max_preview=max_preview)
                
            self.stdout.write(f"  Linhas lidas: {result.rows}")
            self.stdout.write(f"  Vinculos criados: {result.linked}")
            self.stdout.write(f"  Ignorados/Pulados: {result.skipped}")
            
            if result.errors:
                self.stdout.write(self.style.WARNING(f"  Erros encontrados ({len(result.errors)}):"))
                for err in result.errors[:10]:
                    self.stdout.write(self.style.ERROR(f"    - {err}"))
                if len(result.errors) > 10:
                    self.stdout.write(f"    ... e mais {len(result.errors) - 10} erro(s).")

            if result.preview and not apply:
                self.stdout.write("\n--- Pre-visualizacao (Amostra) ---")
                for item in result.preview[:10]:
                    self.stdout.write(f"Peça(s): {item['part']}")
                    self.stdout.write(f"  Busca Veículo: {item['query']}")
                    self.stdout.write(f"  Modelos encontrados ({item['vehicle_count']}):")
                    for v in item['vehicles'][:3]:
                        self.stdout.write(f"    - {v}")
                    if len(item['vehicles']) > 3:
                        self.stdout.write("    - ...")
                if len(result.preview) > 10:
                    self.stdout.write(f"... e mais {len(result.preview) - 10} item(ns) na pre-visualizacao.")

        if not apply:
            self.stdout.write(self.style.WARNING("\nATENCAO: Rodando em modo de pre-visualizacao. Use --apply para salvar os vinculos."))
        else:
            self.stdout.write(self.style.SUCCESS("\nSucesso! Todos os vinculos foram aplicados no banco de dados."))
