"""Gera uma cópia de segurança completa do banco: python manage.py backup

Cria backups/familia-em-conta-AAAAMMDD-HHMM.json (formato do Django, restaurável com
`python manage.py loaddata <arquivo>` em um banco vazio já migrado). Mantém os 30 mais recentes.
"""
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils import timezone


class Command(BaseCommand):
    help = "Exporta todos os dados para backups/ (JSON)"

    def add_arguments(self, parser):
        parser.add_argument("--pasta", default=str(Path(settings.BASE_DIR) / "backups"))
        parser.add_argument("--manter", type=int, default=30)

    def handle(self, *args, pasta, manter, **opts):
        destino = Path(pasta)
        destino.mkdir(parents=True, exist_ok=True)
        arquivo = destino / f"familia-em-conta-{timezone.localtime():%Y%m%d-%H%M}.json"
        with open(arquivo, "w", encoding="utf-8") as f:
            call_command("dumpdata", "auth.user", "financas", natural_foreign=True, indent=1, stdout=f)
        antigos = sorted(destino.glob("familia-em-conta-*.json"))[:-manter]
        for a in antigos:
            a.unlink()
        self.stdout.write(self.style.SUCCESS(f"Backup salvo em {arquivo}"))
