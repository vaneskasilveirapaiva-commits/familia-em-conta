"""Cria uma família de demonstração com dois usuários: python manage.py dados_demo

Os dados recebem o selo "exemplo" e podem ser removidos em Família → Remover dados de exemplo.
Não use em produção.
"""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from financas import servicos as sv
from financas.demo import carregar_demo
from financas.models import Convite

User = get_user_model()
SENHA = "demo-familia-2026"


class Command(BaseCommand):
    help = "Cria usuários e dados fictícios de demonstração"

    def handle(self, *args, **opts):
        if User.objects.filter(username="maria@demo.com").exists():
            self.stdout.write("Dados de demonstração já existem.")
            return
        maria = User.objects.create_user("maria@demo.com", "maria@demo.com", SENHA, first_name="Maria")
        joao = User.objects.create_user("joao@demo.com", "joao@demo.com", SENHA, first_name="João")
        m = sv.criar_familia_para(maria, "Família Oliveira (demonstração)")
        sv.aceitar_convite(joao, Convite.objects.create(familia=m.familia, criado_por=m))
        carregar_demo(m)
        self.stdout.write(self.style.SUCCESS(f"Pronto! Entre com maria@demo.com (admin) ou joao@demo.com — senha: {SENHA}"))
