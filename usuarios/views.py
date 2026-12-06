"""Vistas de la app de usuarios."""
from django import forms
from django.contrib.auth.decorators import login_required, user_passes_test
from django.shortcuts import render, redirect
from django.contrib import messages
from django.conf import settings

from pagos.views import is_padre

BOT_USERNAME = getattr(settings, "TELEGRAM_BOT_USERNAME", "divino_nino_iti_bot")


class PerfilPadreForm(forms.Form):
    """Formulario para editar teléfono y correo del apoderado."""
    telefono = forms.CharField(
        label="Teléfono (WhatsApp)",
        max_length=20,
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Ej: 987654321"}),
    )
    email = forms.EmailField(
        label="Correo electrónico",
        required=False,
        widget=forms.EmailInput(attrs={"placeholder": "Ej: correo@ejemplo.com"}),
    )


@login_required
@user_passes_test(is_padre)
def perfil_padre(request):
    """Perfil del padre/apoderado con la vinculación 1-clic a Telegram y
    edición de datos de contacto (teléfono y correo)."""
    usuario = request.user
    if not usuario.telegram_link_token:
        import uuid
        usuario.telegram_link_token = uuid.uuid4().hex
        usuario.save(update_fields=["telegram_link_token"])

    enlace = f"https://t.me/{BOT_USERNAME}?start={usuario.telegram_link_token}"
    vinculado = bool(usuario.telegram_chat_id)

    if request.method == "POST":
        form = PerfilPadreForm(request.POST)
        if form.is_valid():
            telefono = form.cleaned_data.get("telefono", "").strip() or None
            email = form.cleaned_data.get("email", "").strip() or None
            if telefono is not None:
                usuario.telefono = telefono
            if email is not None:
                usuario.email = email
            usuario.save(update_fields=["telefono", "email"])
            messages.success(request, "Datos de contacto actualizados correctamente.")
            return redirect("perfil_padre")
    else:
        form = PerfilPadreForm(initial={
            "telefono": usuario.telefono or "",
            "email": usuario.email or "",
        })

    return render(request, "padre/perfil.html", {
        "usuario": usuario,
        "enlace": enlace,
        "bot_username": BOT_USERNAME,
        "vinculado": vinculado,
        "chat_id": usuario.telegram_chat_id,
        "form": form,
    })
