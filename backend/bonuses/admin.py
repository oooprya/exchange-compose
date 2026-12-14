from django.contrib import admin
from unfold.admin import ModelAdmin

from bonuses.models import BonusMonthClose, DealBonus


@admin.register(DealBonus)
class DealBonusAdmin(ModelAdmin):
    list_display = (
        "order", "manager", "deal_type", "status", "bonus_amount",
        "actual_bonus_amount", "created_at",
    )
    list_filter = ("deal_type", "status", "is_finalized")
    search_fields = ("order__id", "manager__user__username")
    readonly_fields = ("created_at", "updated_at")


@admin.register(BonusMonthClose)
class BonusMonthCloseAdmin(ModelAdmin):
    list_display = (
        "manager", "year", "month", "deal_count", "preliminary_amount",
        "actual_amount", "final_amount", "closed_by", "closed_at",
    )
    list_filter = ("year", "month")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False