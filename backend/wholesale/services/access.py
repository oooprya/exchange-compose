def is_boss(user):
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    staff = getattr(user, "staffprofile", None)
    return bool(staff and staff.is_active and staff.role == "boss")
