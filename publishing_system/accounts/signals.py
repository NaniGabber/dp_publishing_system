from typing import Any

from django.db.models.signals import post_save
from django.dispatch import receiver
from django.contrib.auth.models import User
from accounts.models import Profile


@receiver(post_save, sender=User)
def create_user_profile(
    sender: Any,
    instance: User,
    created: bool,
    **kwargs: Any,
) -> None:
    if created:
        Profile.objects.get_or_create(
            user=instance
        )  # краще ніж create, бо у випадку існування профіля,
        # повертається існуючий, а не помилка створення


@receiver(post_save, sender=User)
def save_user_profile(sender: Any, instance: User, **kwargs: Any) -> None:
    if hasattr(instance, "profile"):
        instance.profile.save()
