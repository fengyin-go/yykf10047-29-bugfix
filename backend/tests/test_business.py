#跨模块测试-实验记录协作台
import pytest
from app.store import store
from app.services import SERVICES

class TestCrossModule:
    def test_seed_loaded(self):
        assert len(store.module_names()) >= 18

    def test_create_confirm(self):
        svc = list(SERVICES.values())[0]
        entry, missing = svc.create_entry(dict(zip(svc.LIST_FIELDS, svc.LIST_FIELDS)))
        assert entry is not None
        assert entry["status"] == svc.STATUS_ORDER[0]

    def test_all_listable(self):
        for name in store.module_names():
            svc = SERVICES.get(name)
            if svc:
                items, total = svc.list_entries(page=1, size=5)
                assert total >= 0

    def test_invalid_action(self):
        svc = list(SERVICES.values())[0]
        result, msg = svc.run_action(99999, "fake")
        assert result is None

    def test_missing_required(self):
        svc = list(SERVICES.values())[0]
        if svc.REQUIRED_FIELDS:
            entry, missing = svc.create_entry({})
            assert entry is None
            assert len(missing) > 0

    def test_snapshot(self):
        for svc in SERVICES.values():
            snap = svc.domain_snapshot()
            assert snap["module"] == svc.MODULE
            assert "count" in snap

    def test_negative_action(self):
        for svc in SERVICES.values():
            if svc.NEGATIVE_ACTIONS:
                items, _ = svc.list_entries(page=1, size=5)
                if items:
                    entry = svc.get_entry(items[0]["id"])
                    if entry:
                        result, _ = svc.run_action(entry["id"], svc.NEGATIVE_ACTIONS[0])
                        if result:
                            assert result.get("abnormal")
                            break

    def test_overview(self):
        ov = store.overview()
        assert "cards" in ov


class TestCalibrationCoverage:
    """观测记录按实际校准凭证判定有效期限：登记与记录确认两个入口。"""

    def _register(self, svc, values):
        entry, missing = svc.create_entry(values)
        assert not missing
        assert entry is not None
        return entry

    def test_observation_uses_actual_certificate(self):
        obs = SERVICES["observation"]
        inst = SERVICES["instrument"]
        dev = SERVICES["deviation"]

        # 校准证明 I18：6月1日校准，有效期至6月30日
        cert = self._register(inst, {
            "仪器名称": "I18", "校准日期": "2026-06-01", "校准结果": "合格",
            "下次校准": "2026-06-30", "负责人": "校准员", "附注": ""})

        # 6月10日读数在期限内，不能误判超期
        in_window = self._register(obs, {
            "观测时间": "2026-06-10", "观测指标": "温度", "测量数值": "25.0",
            "仪器编号": "I18", "负责人": "观测员", "附注": ""})
        assert in_window["abnormal"] is False
        assert "2026-06-30" in in_window["校准依据"]

        # 7月1日读数超出有效期，登记即标异常并生成偏差记录
        overdue = self._register(obs, {
            "观测时间": "2026-07-01", "观测指标": "温度", "测量数值": "26.0",
            "仪器编号": "I18", "负责人": "观测员", "附注": ""})
        assert overdue["abnormal"] is True
        deviations, _ = dev.list_entries(filters={"偏差描述": "I18"})
        assert any("I18" in row["偏差描述"] for row in deviations)

        # 记录确认后不能静默变正常，回执须显示证据无法覆盖该日
        confirmed, message = obs.run_action(overdue["id"], "记录确认")
        assert confirmed["status"] == "已确认"
        assert confirmed["abnormal"] is True
        assert "超期" in message and "2026-07-01" in message

        # 补证：更正有效期至7月31日，重开后记录确认采用新凭证
        corrected = self._register(inst, {
            "仪器名称": "I18", "校准日期": "2026-06-01", "校准结果": "合格",
            "下次校准": "2026-07-31", "负责人": "校准员", "附注": "更正有效期"})
        obs.run_action(overdue["id"], "提交确认")
        confirmed, message = obs.run_action(overdue["id"], "记录确认")
        assert confirmed["abnormal"] is False
        assert "2026-07-31" in confirmed["校准依据"]
        assert str(corrected["id"]) in message

        # 撤回补证并重开两笔观测：新核验不能把失效凭证算作当前资格
        inst.run_action(corrected["id"], "撤回记录")
        obs.run_action(overdue["id"], "提交确认")
        rechecked, _ = obs.run_action(overdue["id"], "记录确认")
        assert rechecked["abnormal"] is True
        assert rechecked["校准依据"].startswith("无仪器I18")
        obs.run_action(in_window["id"], "提交确认")
        rechecked_in, _ = obs.run_action(in_window["id"], "记录确认")
        assert rechecked_in["abnormal"] is False

        # 已受理的判定可回查当时的依据（含已撤回凭证的那次）
        history = rechecked["核验记录"]
        assert any("2026-07-31" in item["依据"] for item in history)
        assert any(item["结论"] == "超期未覆盖" for item in history)

        # 同名不同设备不能互相充抵
        other_device = self._register(obs, {
            "观测时间": "2026-06-10", "观测指标": "温度", "测量数值": "25.0",
            "仪器编号": "I18-2", "负责人": "观测员", "附注": ""})
        assert other_device["abnormal"] is True

        # 原始凭证本身未受牵连，仍可校准确认
        cert_now = inst.get_entry(cert["id"])
        assert cert_now["status"] != "已撤回"

if __name__ == "__main__":
    pytest.main([__file__, "-v"])
