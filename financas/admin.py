from django.contrib import admin

from .models import Categoria, ContaFixa, Convite, Familia, Lancamento, Membro, Orcamento


class MembroInline(admin.TabularInline):
    model = Membro
    extra = 0


@admin.register(Familia)
class FamiliaAdmin(admin.ModelAdmin):
    list_display = ["nome", "criada_em"]
    inlines = [MembroInline]


@admin.register(Lancamento)
class LancamentoAdmin(admin.ModelAdmin):
    list_display = ["data", "tipo", "valor", "descricao", "categoria", "escopo", "autor", "familia"]
    list_filter = ["tipo", "escopo", "familia"]
    search_fields = ["descricao"]


admin.site.register([Categoria, ContaFixa, Convite, Membro, Orcamento])
