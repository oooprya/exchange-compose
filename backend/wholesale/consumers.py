import json

from asgiref.sync import sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer

GROUP_NAME = "dashboard_global"

# Ключи, которые видит только boss/superuser
BOSS_ONLY_TOP = {
    "profit", "profit_total", "profit_usd", "profit_streams",
    "revaluation", "profit_report", "average_inventory_costs",
}
BOSS_ONLY_GLOBAL = {"profit", "profit_usd", "profit_uah"}


class DashboardConsumer(AsyncWebsocketConsumer):

    async def connect(self):
        # group_name задаём до любых проверок: disconnect() вызывается
        # и для отклонённого подключения
        self.group_name = GROUP_NAME
        self.is_boss = False

        user = self.scope.get("user")
        allowed, is_boss = await sync_to_async(self._resolve_access)(user)
        if not allowed:
            await self.close(code=4403)
            return

        self.is_boss = is_boss
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        group = getattr(self, "group_name", None)
        if group:
            await self.channel_layer.group_discard(group, self.channel_name)

    @staticmethod
    def _resolve_access(user):
        """Возвращает (доступ разрешён, это boss). Все запросы к БД — здесь."""
        if not user or not user.is_authenticated:
            return False, False
        if user.is_superuser:
            return True, True
        staff = getattr(user, "staffprofile", None)
        if not staff or not staff.is_active:
            return False, False
        return True, staff.role == "boss"

    async def balance_update(self, event):
        data = dict(event["data"])

        if not self.is_boss:
            for key in BOSS_ONLY_TOP:
                data.pop(key, None)
            global_totals = data.get("global_totals")
            if isinstance(global_totals, dict):
                global_totals = {
                    k: v for k, v in global_totals.items()
                    if k not in BOSS_ONLY_GLOBAL
                }
                data["global_totals"] = global_totals

        await self.send(text_data=json.dumps(data, default=str))
