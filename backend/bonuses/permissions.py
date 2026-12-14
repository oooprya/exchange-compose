def can_review_bonuses(user):
    if not user or not user.is_authenticated:
        return False
    try:
        profile = user.staffprofile
    except AttributeError:
        return False
    return profile.is_active and profile.role in {"senior", "boss"}


def can_manage_bonus_payouts(user):
    if not user or not user.is_authenticated:
        return False
    try:
        profile = user.staffprofile
    except AttributeError:
        return False
    return profile.is_active and profile.role == "boss"