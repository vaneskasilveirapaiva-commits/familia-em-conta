def familia(request):
    membro = getattr(request, "membro", None)
    if membro is None and getattr(request, "user", None) and request.user.is_authenticated:
        membro = getattr(request.user, "membro", None)
    return {"membro": membro, "familia_atual": membro.familia if membro else None}
