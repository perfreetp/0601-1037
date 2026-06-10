import urllib.request
import json
import sys
import io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

BASE = "http://localhost:8000"

def get(url):
    resp = urllib.request.urlopen(BASE + url)
    return json.loads(resp.read())

def post(url, data=None):
    body = json.dumps(data or {}).encode("utf-8")
    req = urllib.request.Request(
        BASE + url,
        data=body,
        headers={"Content-Type": "application/json"}
    )
    resp = urllib.request.urlopen(req)
    return json.loads(resp.read())

OK = "[OK]"
WARN = "[!!]"
INFO = "[..]"

print("=" * 60)
print("保险理赔AI初审平台 - 接口验证测试")
print("=" * 60)

print("\n1. 健康检查...")
h = get("/api/v1/health")
print(f"   {OK} {h}")

print("\n2. 根路径...")
r = get("/")
print(f"   {OK} {r['service']} v{r['version']}")

print("\n3. 提交案件...")
case = post("/api/v1/cases", {
    "claimant_name": "张三",
    "claimant_id_number": "110101199001011234",
    "claimant_phone": "13800138000",
    "insured_name": "张三",
    "insured_id_number": "110101199001011234",
    "policy_number": "POL202300012345",
    "accident_date": "2024-01-10",
    "claim_amount": 45000.00,
    "claim_type": "意外医疗",
    "description": "因摔倒导致左腿骨折住院治疗",
    "submitted_by": "理赔专员小王"
})
case_id = case["id"]
case_no = case["case_number"]
print(f"   {OK} 案件ID={case_id}, 案件号={case_no}, 状态={case['status']}")

print("\n4. 查询案件列表...")
lst = get("/api/v1/cases")
print(f"   {OK} 共 {lst['total']} 个案件")

print("\n5. 执行一键完整处理流程 (OCR->抽取->规则->风险)...")
proc = post(f"/api/v1/cases/{case_id}/process")
print(f"   {OK} 处理完成! 状态={proc['status']}, 风险={proc['risk_level']}, 分数={proc['risk_score']}")

print("\n6. 查询处理进度...")
pg = get(f"/api/v1/cases/{case_id}/progress")
print(f"   {OK} 阶段={pg['current_stage']}, 完成度={pg['stage_percentage']}%")
print(f"      说明={pg['status_description']}")
print(f"      材料={pg['statistics']['materials_uploaded']}, OCR={pg['statistics']['ocr_processed']}, 规则={pg['statistics']['rules_checked']}, 风险={pg['statistics']['risk_factors']}")

print("\n7. 查询规则核对结果...")
rules = get(f"/api/v1/cases/{case_id}/rules")
passed = sum(1 for r in rules if r["passed"])
failed = [r for r in rules if not r["passed"]]
print(f"   {OK} 通过 {passed}/{len(rules)}")
if failed:
    print(f"   {WARN} 未通过:")
    for f in failed[:5]:
        exp = (f.get('explanation') or '')[:60]
        print(f"        - [{f['severity']}] {f['rule_name']}: {exp}")

print("\n8. 查询风险评估结果...")
risk = get(f"/api/v1/cases/{case_id}/risk")
print(f"   {OK} 等级={risk['risk_level']}, 分数={risk['risk_score']}, 因素={len(risk['factors'])}个")
if risk["factors"]:
    for f in risk["factors"][:3]:
        print(f"   {WARN} {f['factor_name']} (score={f['score']})")

print("\n9. 查询补件清单...")
supp = get(f"/api/v1/cases/{case_id}/supplements")
print(f"   {OK} 缺失材料 {supp['total_count']} 份")
for d in supp["missing_documents"]:
    reason = (d.get('reason') or '')[:50]
    print(f"      [ ] [{d['priority']}] {d['document_name']}: {reason}")

print("\n10. 分派复核人...")
rev = post(f"/api/v1/cases/{case_id}/reviewer", {
    "reviewer_id": "RV001",
    "reviewer_name": "李复核员"
})
print(f"   {OK} 复核人={rev['reviewer_name']}, 状态={rev['status']}")

print("\n11. 提交人工复核意见 (含可解释理由)...")
result = post(f"/api/v1/cases/{case_id}/review", {
    "reviewer_id": "RV001",
    "reviewer_name": "李复核员",
    "review_result": "supplement",
    "comments": "缺少关键材料，请补充",
    "decision_reason": "经核对：1.缺少保单原件无法确认保险责任范围；2.住院发票金额与申请金额存在5000元差异需核实；3.缺少费用明细清单无法判断用药合理性。建议申请人补充上述材料后重新提交。",
    "adjusted_amount": 40000.00
})
print(f"   {OK} 复核结果={result['review_result']}, 调整金额={result['adjusted_amount']}")

print("\n12. 导出审查摘要...")
sm = get(f"/api/v1/cases/{case_id}/summary")
print(f"   {OK} 摘要生成成功!")
print(f"      案件={sm['case_number']}, 金额={sm['claim_amount']}")
print(f"      抽取字段: {len(sm['extracted_fields'])}个, 规则: {len(sm['rule_results'])}项, 风险: {len(sm['risk_factors'])}个")
print(f"      复核决策={sm['review_decision']}")
if sm["review_reason"]:
    print(f"      决策理由: {sm['review_reason'][:80]}...")

print("\n13. 撤回重审...")
wd = post(f"/api/v1/cases/{case_id}/withdraw", {
    "reason": "复核人误操作，需重新审核",
    "operator": "系统管理员"
})
print(f"   {OK} 撤回成功! 新状态={wd['status']}, 风险等级重置={wd['risk_level']}")

print("\n14. 查询调用日志统计...")
stats = get("/api/v1/logs/statistics/summary")
print(f"   {OK} 总调用={stats['total_calls']}, 成功={stats['success_calls']}, 失败={stats['error_calls']}")
print(f"      成功率={stats['success_rate']}%, 平均耗时={stats['avg_duration_ms']}ms")
if stats["top_apis"]:
    print("      热门接口:")
    for a in stats["top_apis"][:5]:
        print(f"        - {a['api_name']}: {a['count']}次")

print("\n" + "=" * 60)
print("ALL TESTS PASSED - 所有接口验证通过! 服务运行正常。")
print("=" * 60)
print("\nSwagger文档: http://localhost:8000/docs")
print("ReDoc文档:   http://localhost:8000/redoc")
print("数据库文件: insurance_claims.db (SQLite)")
print("上传目录:   uploads/")
