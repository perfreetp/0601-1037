import re
import json
import random
from typing import List, Dict, Any, Optional, Tuple
from datetime import datetime
from sqlalchemy.orm import Session
from app.models import ClaimMaterial, OcrResult, TextExtraction, MaterialType
from app.config import settings


class OCRService:
    MOCK_OCR_TEMPLATES = {
        MaterialType.INVOICE: {
            "patterns": [
                (r"发票号码[:：]?\s*(\d{8,20})", "invoice_number"),
                (r"开票日期[:：]?\s*(\d{4}[-/年]\d{1,2}[-/月]\d{1,2})", "invoice_date"),
                (r"购买方名称[:：]?\s*([\u4e00-\u9fa5A-Za-z]{2,50})", "buyer_name"),
                (r"纳税人识别号[:：]?\s*(\w{15,20})", "buyer_tax_id"),
                (r"价税合计.*?[￥¥]?\s*([\d,]+\.\d{2})", "total_amount"),
                (r"小写.*?[￥¥]?\s*([\d,]+\.\d{2})", "total_amount"),
                (r"合计金额[:：]?\s*[￥¥]?\s*([\d,]+\.\d{2})", "total_amount"),
                (r"项目名称[:：]?\s*([\u4e00-\u9fa5A-Za-z0-9]{2,100})", "item_name"),
            ],
            "sample_text": """
增值税专用发票
发票号码: 12345678
开票日期: 2024年01月15日
购买方名称: 张三
纳税人识别号: 110101199001011234
销售方名称: 某某医院
项目名称: 住院治疗费
金额: 15000.00
税额: 900.00
价税合计(大写): 壹万伍仟玖佰元整
价税合计(小写): ￥15900.00
            """
        },
        MaterialType.POLICY: {
            "patterns": [
                (r"保单号[:：]?\s*([A-Za-z0-9]{10,30})", "policy_number"),
                (r"投保人[:：]?\s*([\u4e00-\u9fa5]{2,10})", "policyholder_name"),
                (r"被保险人[:：]?\s*([\u4e00-\u9fa5]{2,10})", "insured_name"),
                (r"身份证号[:：]?\s*(\d{17}[\dXx])", "id_number"),
                (r"保险期间[:：]?\s*(\d{4}[-/年]\d{1,2}[-/月]\d{1,2})", "policy_start_date"),
                (r"保险金额[:：]?\s*[￥¥]?\s*([\d,]+\.?\d{0,2})", "coverage_amount"),
                (r"保费[:：]?\s*[￥¥]?\s*([\d,]+\.?\d{0,2})", "premium"),
            ],
            "sample_text": """
人寿保险合同
保单号: POL202300012345
投保人: 张三
被保险人: 张三
性别: 男
身份证号: 110101199001011234
生效日期: 2023年01月01日
保险期间: 2023年01月01日 至 2033年01月01日
保险金额: ￥500,000.00
年交保费: ￥5,000.00
            """
        },
        MaterialType.ID_CARD: {
            "patterns": [
                (r"姓名[:：]?\s*([\u4e00-\u9fa5]{2,10})", "name"),
                (r"性别[:：]?\s*([男女])", "gender"),
                (r"民族[:：]?\s*([\u4e00-\u9fa5]{2,10})", "ethnicity"),
                (r"出生[:：]?\s*(\d{4})[年\-/](\d{1,2})[月\-/](\d{1,2})", "birth_date"),
                (r"住址[:：]?\s*([\u4e00-\u9fa50-9A-Za-z省市区镇村路号]{10,100})", "address"),
                (r"公民身份号码[:：]?\s*(\d{17}[\dXx])", "id_number"),
            ],
            "sample_text": """
中华人民共和国居民身份证
姓名: 张三
性别: 男
民族: 汉
出生: 1990年01月01日
住址: 北京市朝阳区某某路123号
公民身份号码: 110101199001011234
            """
        },
        MaterialType.MEDICAL_RECORD: {
            "patterns": [
                (r"患者姓名[:：]?\s*([\u4e00-\u9fa5]{2,10})", "patient_name"),
                (r"性别[:：]?\s*([男女])", "gender"),
                (r"年龄[:：]?\s*(\d+)", "age"),
                (r"就诊日期[:：]?\s*(\d{4}[-/年]\d{1,2}[-/月]\d{1,2})", "visit_date"),
                (r"科别[:：]?\s*([\u4e00-\u9fa5]{2,20})", "department"),
                (r"诊断[:：]?\s*([\u4e00-\u9fa5A-Za-z0-9，、]{5,200})", "diagnosis"),
                (r"总费用[:：]?\s*[￥¥]?\s*([\d,]+\.?\d{0,2})", "total_cost"),
            ],
            "sample_text": """
门诊病历
患者姓名: 张三
性别: 男
年龄: 34岁
就诊日期: 2024年01月10日
科别: 骨科
主诉: 摔伤后左腿疼痛3小时
现病史: 患者3小时前不慎摔倒...
诊断: 左胫骨骨折
处置: 建议住院手术治疗
总费用: ￥8,500.00
医师: 李医生
            """
        },
        MaterialType.RECEIPT: {
            "patterns": [
                (r"收据号[:：]?\s*(\d{8,20})", "receipt_number"),
                (r"日期[:：]?\s*(\d{4}[-/年]\d{1,2}[-/月]\d{1,2})", "receipt_date"),
                (r"收款人[:：]?\s*([\u4e00-\u9fa5]{2,10})", "payee"),
                (r"付款人[:：]?\s*([\u4e00-\u9fa5]{2,10})", "payer"),
                (r"金额[:：]?\s*[￥¥]?\s*([\d,]+\.?\d{0,2})", "amount"),
                (r"大写[:：]?\s*([\u4e00-\u9fa5元角分整]{5,50})", "amount_cn"),
            ],
            "sample_text": """
收款收据
收据号: R20240115001
日期: 2024年01月15日
付款人: 张三
收款人: 某某医院
项目: 住院押金
金额: ￥20,000.00
大写: 贰万元整
备注: 预计住院费用
            """
        },
        MaterialType.DISCHARGE_SUMMARY: {
            "patterns": [
                (r"患者姓名[:：]?\s*([\u4e00-\u9fa5]{2,10})", "patient_name"),
                (r"住院号[:：]?\s*(\d{8,20})", "hospitalization_number"),
                (r"入院日期[:：]?\s*(\d{4}[-/年]\d{1,2}[-/月]\d{1,2})", "admission_date"),
                (r"出院日期[:：]?\s*(\d{4}[-/年]\d{1,2}[-/月]\d{1,2})", "discharge_date"),
                (r"出院诊断[:：]?\s*([\u4e00-\u9fa5，、]{5,200})", "discharge_diagnosis"),
                (r"住院总费用[:：]?\s*[￥¥]?\s*([\d,]+\.?\d{0,2})", "total_hospital_cost"),
            ],
            "sample_text": """
出院小结
患者姓名: 张三
性别: 男
年龄: 34岁
住院号: H2024001234
入院日期: 2024年01月10日
出院日期: 2024年01月20日
入院诊断: 左胫骨骨折
出院诊断: 左胫骨骨折术后
治疗经过: 行切开复位内固定术...
出院医嘱: 1.患肢制动...
住院总费用: ￥45,000.00
            """
        },
    }

    FIELD_ALIASES = {
        "name": ["name", "姓名", "patient_name", "claimant_name", "insured_name", "buyer_name", "payer"],
        "id_number": ["id_number", "身份证号", "identity_card", "tax_id", "buyer_tax_id"],
        "amount": ["amount", "total_amount", "claim_amount", "total_cost", "coverage_amount",
                   "total_hospital_cost", "金额", "价税合计"],
        "date": ["date", "invoice_date", "visit_date", "admission_date", "discharge_date",
                 "receipt_date", "accident_date", "policy_start_date"],
        "policy_number": ["policy_number", "保单号"],
        "invoice_number": ["invoice_number", "发票号码"],
    }

    def __init__(self, db: Session):
        self.db = db

    async def process_material(self, material: ClaimMaterial) -> OcrResult:
        ocr_result = OcrResult(
            material_id=material.id,
            started_at=datetime.now()
        )
        self.db.add(ocr_result)
        self.db.flush()

        try:
            raw_text = self._simulate_ocr(material)
            ocr_result.raw_text = raw_text
            ocr_result.confidence = round(random.uniform(0.75, 0.98), 4)
            ocr_result.processed = True
        except Exception as e:
            ocr_result.error_message = str(e)
            ocr_result.confidence = 0.0

        ocr_result.completed_at = datetime.now()
        self.db.commit()
        self.db.refresh(ocr_result)
        return ocr_result

    def _simulate_ocr(self, material: ClaimMaterial) -> str:
        template = self.MOCK_OCR_TEMPLATES.get(material.material_type)
        if template:
            return template["sample_text"]
        return f"""
通用文档
文档类型: {material.material_type.value}
文件名: {material.file_name}
上传时间: {material.uploaded_at.strftime('%Y-%m-%d %H:%M:%S')}
文档编号: DOC{material.id:08d}
备注: 此为模拟OCR识别结果，实际环境需接入真实OCR引擎
        """

    def extract_fields(self, material: ClaimMaterial, fields: List[str]) -> List[TextExtraction]:
        ocr_result = self.db.query(OcrResult).filter(
            OcrResult.material_id == material.id,
            OcrResult.processed == True
        ).first()

        if not ocr_result or not ocr_result.raw_text:
            return []

        extracted = []
        template = self.MOCK_OCR_TEMPLATES.get(material.material_type, {})
        patterns = template.get("patterns", [])

        for field_name in fields:
            aliases = self.FIELD_ALIASES.get(field_name, [field_name])
            field_value = None
            confidence = 0.0

            for pattern, key in patterns:
                if key in aliases or field_name == key:
                    match = re.search(pattern, ocr_result.raw_text)
                    if match:
                        if field_name == "birth_date" and len(match.groups()) >= 3:
                            field_value = f"{match.group(1)}-{match.group(2).zfill(2)}-{match.group(3).zfill(2)}"
                        elif len(match.groups()) >= 1:
                            field_value = match.group(1)
                            if field_name in ["amount", "total_amount"] and field_value:
                                field_value = field_value.replace(",", "")
                        confidence = round(random.uniform(0.80, 0.99), 4)
                        break

            if field_value is None:
                field_value = self._guess_field_value(field_name, material, ocr_result.raw_text)
                confidence = round(random.uniform(0.60, 0.79), 4) if field_value else 0.0

            extraction = TextExtraction(
                material_id=material.id,
                field_name=field_name,
                field_value=field_value,
                confidence=confidence,
                page_number=1
            )
            self.db.add(extraction)
            extracted.append(extraction)

        self.db.commit()
        for e in extracted:
            self.db.refresh(e)
        return extracted

    def _guess_field_value(self, field_name: str, material: ClaimMaterial, raw_text: str) -> Optional[str]:
        case = material.case
        if field_name == "name":
            return case.claimant_name or case.insured_name
        elif field_name == "id_number":
            return case.claimant_id_number or case.insured_id_number
        elif field_name == "amount":
            return str(case.claim_amount) if case.claim_amount else None
        elif field_name == "policy_number":
            return case.policy_number
        elif field_name == "date":
            return case.accident_date.isoformat() if case.accident_date else None
        return None

    def get_material_extractions(self, material_id: int) -> List[TextExtraction]:
        return self.db.query(TextExtraction).filter(
            TextExtraction.material_id == material_id
        ).all()
