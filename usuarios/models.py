from django.db import models
from django.contrib.auth.models import AbstractUser
import uuid


class Usuario(AbstractUser):
    telefono = models.CharField("Teléfono", max_length=20, blank=True, null=True, help_text="Número de celular para WhatsApp")
    es_padre = models.BooleanField("Es Padre/Apoderado", default=False, help_text="Indica si este usuario es un padre de familia")
    telegram_chat_id = models.CharField(
        "Chat ID de Telegram", max_length=50, blank=True, null=True,
        help_text="ID del chat de Telegram para envío directo de avisos"
    )
    telegram_link_token = models.CharField(
        "Token de vinculación Telegram", max_length=64, unique=True, blank=True, null=True,
        help_text="Token de 1 clic para vincular el chat de Telegram (t.me/...?start=<token>)"
    )
    class Meta:
        verbose_name = "Usuario"
        verbose_name_plural = "Usuarios"
    
    def __str__(self):
        if self.first_name and self.last_name:
            return f"{self.first_name} {self.last_name}"
        return self.username
    
    @property
    def notificaciones_no_leidas_count(self):
        """Cuenta las notificaciones no leídas del usuario."""
        if self.es_padre:
            from notificaciones.models import Notificacion
            return Notificacion.objects.filter(padre=self, leido=False).count()
        return 0

    def save(self, *args, **kwargs):
        if not self.telegram_link_token:
            self.telegram_link_token = uuid.uuid4().hex
        super().save(*args, **kwargs)
