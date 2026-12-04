"""观测记录领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.store import store


class ObservationService(BaseModuleService):
    MODULE = "observation"
    ENTITY = "观测记录"
    OPERATION_TERM = "记录确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["观测时间", "观测指标", "测量数值", "仪器编号", "负责人", "附注"]
    REQUIRED_FIELDS = ["观测时间", "观测指标", "测量数值"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"记录确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def create_entry(self, values):
        # 登记与偏差记录落在同一事务，校准台账读取保持同一快照。
        with store.edit(self.MODULE, "deviation"):
            return self._create_entry(values)

    def after_create(self, entry):
        covered, basis = self._verify_calibration(entry)
        self._record_verdict(entry, "登记", covered, basis)
        if not covered:
            self._raise_deviation(entry, basis)

    def after_action(self, entry, action):
        if action not in ("记录确认", "提交确认"):
            return ""
        # 确认/复核时按当前有效凭证重新核验，超期观测不能静默变正常。
        covered, basis = self._verify_calibration(entry)
        self._record_verdict(entry, action, covered, basis)
        verdict = "期限内" if covered else "超期未覆盖"
        return f"；校准核验{verdict}：{basis}"

    def _verify_calibration(self, entry):
        """按实际仪器与观测日期核对当前有效校准凭证，返回 (是否覆盖, 依据说明)。"""
        inst_id = str(entry.get("仪器编号") or "").strip()
        obs_day = str(entry.get("观测时间") or "").strip()[:10]
        if not inst_id or not obs_day:
            return False, "缺少仪器编号或观测时间，无法核对校准凭证"
        covering = []
        for row in store.rows("instrument"):
            if row.get("status") == "已撤回":
                continue  # 已撤回的失效凭证不算当前资格
            if str(row.get("仪器名称") or "").strip() != inst_id:
                continue  # 只认实际仪器本人凭证，同名不同设备不能互相充抵
            start = str(row.get("校准日期") or "").strip()[:10]
            end = str(row.get("下次校准") or "").strip()[:10]
            if not start or obs_day < start:
                continue
            if end and obs_day > end:
                continue
            covering.append((start, end, int(row.get("id", 0))))
        if not covering:
            return False, f"无仪器{inst_id}有效校准凭证覆盖观测日{obs_day}"
        start, end, cert_id = max(covering)
        span = f"{start}至{end}" if end else f"{start}起"
        return True, f"校准凭证#{cert_id}（仪器{inst_id}，有效期{span}）覆盖观测日{obs_day}"

    def _record_verdict(self, entry, stage, covered, basis):
        """采用结果回写观测复核列表，并留存可回查当时决定的核验历史。"""
        entry["abnormal"] = not covered
        entry["校准依据"] = basis
        entry.setdefault("核验记录", []).append({
            "环节": stage,
            "结论": "期限内" if covered else "超期未覆盖",
            "依据": basis,
        })

    def _raise_deviation(self, entry, basis):
        rows = store.rows("deviation")
        did = max((int(r.get("id", 0)) for r in rows), default=0) + 1
        rows.append({
            "id": did,
            "偏差描述": f"仪器{entry.get('仪器编号', '')}校准过期后仍在使用",
            "发现时间": entry.get("观测时间"),
            "影响评估": "数据可信度下降",
            "纠正措施": "重新校准后复测",
            "负责人": entry.get("负责人", ""),
            "附注": basis,
            "status": "草稿",
            "pending": True,
            "abnormal": False,
        })
