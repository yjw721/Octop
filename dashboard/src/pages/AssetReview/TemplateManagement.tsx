import { useEffect, useState } from "react";
import { Button, Card, Col, Empty, Input, Row, Select, Space, Table, Tag, Typography, message } from "antd";
import { assetReviewApi, assetReviewDocumentApi, assetReviewTemplateApi } from "../../api/modules/assetReview";
import type { AssetReviewProject, AssetReviewDocument, AssetReviewReportTemplate, AssetReviewDictionaryField } from "../../api/modules/assetReview";

const { Text, Paragraph } = Typography;

export default function TemplateManagement() {
  const [projects, setProjects] = useState<AssetReviewProject[]>([]);
  const [projectId, setProjectId] = useState<string>();
  const [documents, setDocuments] = useState<AssetReviewDocument[]>([]);
  const [templates, setTemplates] = useState<AssetReviewReportTemplate[]>([]);
  const [dictionaryFields, setDictionaryFields] = useState<AssetReviewDictionaryField[]>([]);
  const [selectedTemplateId, setSelectedTemplateId] = useState<string>();
  const [newFieldCode, setNewFieldCode] = useState("");
  const [newFieldName, setNewFieldName] = useState("");
  const [savingField, setSavingField] = useState(false);
  const [chapterCode, setChapterCode] = useState("");
  const [chapterName, setChapterName] = useState("");
  const [chapterFields, setChapterFields] = useState("");
  const [savingChapter, setSavingChapter] = useState(false);
  const [validationResult, setValidationResult] = useState<Awaited<ReturnType<typeof assetReviewTemplateApi.validate>> | null>(null);
  const [validating, setValidating] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [name, setName] = useState("");
  const [code, setCode] = useState("");
  const [businessType, setBusinessType] = useState("");
  const [templateDocumentId, setTemplateDocumentId] = useState<string>();
  const [dictionaryDocumentId, setDictionaryDocumentId] = useState<string>();
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    void assetReviewApi.listProjects().then(setProjects).catch(() => message.error("项目列表加载失败"));
  }, []);

  useEffect(() => {
    if (!projectId) {
      setDocuments([]);
      setTemplates([]);
      setDictionaryFields([]);
      setSelectedTemplateId(undefined);
      return;
    }
    let alive = true;
    Promise.all([
      assetReviewDocumentApi.list(projectId),
      assetReviewTemplateApi.list(projectId),
      assetReviewTemplateApi.listDictionaryFields(projectId),
    ])
      .then(([docs, items, fields]) => {
        if (alive) {
          setDocuments(docs);
          setTemplates(items);
          setDictionaryFields(fields);
          setSelectedTemplateId((current) => current && items.some((item) => item.template_id === current)
            ? current : items[0]?.template_id);
        }
      })
      .catch(() => { if (alive) message.error("项目资料或模板加载失败"); });
    return () => { alive = false; };
  }, [projectId]);

  const importTemplate = async () => {
    if (!projectId || !templateDocumentId || !dictionaryDocumentId) {
      message.warning("请选择项目、Word 报告模板和 Excel 字段字典");
      return;
    }
    setLoading(true);
    try {
      const imported = await assetReviewTemplateApi.import(projectId, {
        template_document_id: templateDocumentId,
        dictionary_document_id: dictionaryDocumentId,
        template_name: name,
        template_code: code,
        business_type: businessType,
      });
      setTemplates(await assetReviewTemplateApi.list(projectId));
      message.success("模板结构与变量映射已导入");
      if (imported.field_mapping.unmapped_count) {
        message.warning(imported.field_mapping.unmapped_count + " 个模板变量尚未纳入字段字典，需补充定义和确认");
      }
    } catch (error) {
      message.error(error instanceof Error ? error.message : "模板导入失败");
    } finally {
      setLoading(false);
    }
  };

  const createDictionaryField = async () => {
    if (!projectId || !newFieldCode.trim() || !newFieldName.trim()) {
      message.warning("请填写字段编码和字段名称");
      return;
    }
    setSavingField(true);
    try {
      await assetReviewTemplateApi.createDictionaryField(projectId, {
        field_code: newFieldCode.trim(),
        field_name: newFieldName.trim(),
        data_type: "Text",
        nullable: true,
        confirmation_status: "pending",
      });
      setDictionaryFields(await assetReviewTemplateApi.listDictionaryFields(projectId));
      setNewFieldCode("");
      setNewFieldName("");
      message.success("字段定义已保存为新版本");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "字段保存失败");
    } finally {
      setSavingField(false);
    }
  };

  const confirmDictionaryField = async (field: AssetReviewDictionaryField) => {
    if (!projectId || field.confirmation_status === "confirmed") return;
    setSavingField(true);
    try {
      await assetReviewTemplateApi.createDictionaryField(projectId, {
        field_code: field.field_code,
        field_name: field.field_name,
        system_name: field.system_name,
        business_definition: field.business_definition,
        data_domain: field.data_domain,
        data_type: field.data_type,
        unit: field.unit,
        currency: field.currency,
        precision_scale: field.precision_scale,
        nullable: field.nullable,
        sensitivity_level: field.sensitivity_level,
        normalization: field.normalization,
        applicable_business_types: field.applicable_business_types,
        source_priority: field.source_priority,
        related_rule_ids: field.related_rule_ids,
        source_document_id: field.source_document_id,
        source_sheet: field.source_sheet,
        source_row: field.source_row,
        confirmation_status: "confirmed",
      });
      setDictionaryFields(await assetReviewTemplateApi.listDictionaryFields(projectId));
      message.success("已创建专业确认版本，历史字段版本保留");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "字段确认失败");
    } finally {
      setSavingField(false);
    }
  };

  const saveMapping = async (
    placeholderKey: string, fieldCode: string, confirmationStatus: "pending" | "confirmed" = "pending",
  ) => {
    if (!projectId || !selectedTemplateId || !fieldCode) return;
    try {
      await assetReviewTemplateApi.updateMapping(projectId, selectedTemplateId, placeholderKey, {
        field_code: fieldCode,
        confirmation_status: confirmationStatus,
      });
      setTemplates(await assetReviewTemplateApi.list(projectId));
      message.success("变量映射已保存，等待专业确认");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "变量映射保存失败");
    }
  };

  const selectedTemplate = templates.find((item) => item.template_id === selectedTemplateId);
  const validateSelectedTemplate = async () => {
    if (!projectId || !selectedTemplateId) return;
    setValidating(true);
    try {
      const result = await assetReviewTemplateApi.validate(projectId, selectedTemplateId);
      setValidationResult(result);
      message[result.publishable ? "success" : "warning"](
        result.publishable ? "模板校验通过，可以发布" : "模板仍有待处理问题，暂不能发布",
      );
    } catch (error) {
      message.error(error instanceof Error ? error.message : "模板校验失败");
    } finally {
      setValidating(false);
    }
  };

  const publishSelectedTemplate = async () => {
    if (!projectId || !selectedTemplateId) return;
    setPublishing(true);
    try {
      await assetReviewTemplateApi.publish(projectId, selectedTemplateId);
      setTemplates(await assetReviewTemplateApi.list(projectId));
      setValidationResult(null);
      message.success("模板已发布");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "模板发布失败，请先完成校验");
    } finally {
      setPublishing(false);
    }
  };

  const saveChapterMapping = async () => {
    if (!projectId || !selectedTemplate || !chapterCode.trim() || !chapterName.trim()) {
      message.warning("请选择模板并填写章节编码和名称");
      return;
    }
    const current = selectedTemplate.structure?.chapter_mappings || [];
    const next = current.filter((item) => item.chapter_code !== chapterCode.trim());
    next.push({
      chapter_code: chapterCode.trim(),
      chapter_name: chapterName.trim(),
      chapter_attribute: "待确认",
      required_field_codes: chapterFields.split(/[;,，；]/).map((item) => item.trim()).filter(Boolean),
      evidence_source: "",
      generation_mode: "待配置",
    });
    setSavingChapter(true);
    try {
      await assetReviewTemplateApi.updateChapters(projectId, selectedTemplate.template_id, next);
      setTemplates(await assetReviewTemplateApi.list(projectId));
      setChapterCode("");
      setChapterName("");
      setChapterFields("");
      message.success("章节映射已保存");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "章节映射保存失败，请检查字段编码");
    } finally {
      setSavingChapter(false);
    }
  };


  const docxOptions = documents.filter((item) => item.document_name.toLowerCase().endsWith(".docx"))
    .map((item) => ({ value: item.document_id, label: item.document_name }));
  const xlsxOptions = documents.filter((item) => item.document_name.toLowerCase().endsWith(".xlsx"))
    .map((item) => ({ value: item.document_id, label: item.document_name }));

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card title="从机构模板导入">
        <Paragraph type="secondary">
          先在“项目资料”上传机构 Word 报告模板（DOCX）和字段字典工作簿（XLSX）。系统提取模板标题、表格和变量，并根据字典中的系统字段名建立映射。未匹配变量不会被猜测定义，而是进入待确认清单。
        </Paragraph>
        <Row gutter={[12, 12]}>
          <Col xs={24} md={12}>
            <Text strong>评估项目</Text>
            <Select showSearch optionFilterProp="label" style={{ width: "100%", marginTop: 6 }}
              placeholder="选择评估项目" value={projectId} onChange={setProjectId}
              options={projects.map((item) => ({ value: item.project_id, label: (item.project_code ? item.project_code + " · " : "") + item.name }))} />
          </Col>
          <Col xs={24} md={12}>
            <Text strong>模板名称</Text>
            <Input value={name} onChange={(event) => setName(event.target.value)} style={{ marginTop: 6 }} maxLength={200} placeholder="输入机构报告模板名称" />
          </Col>
          <Col xs={24} md={12}>
            <Text strong>模板编码</Text>
            <Input value={code} onChange={(event) => setCode(event.target.value)} style={{ marginTop: 6 }} maxLength={80} placeholder="输入稳定的模板编码" />
          </Col>
          <Col xs={24} md={12}>
            <Text strong>业务类型</Text>
            <Input value={businessType} onChange={(event) => setBusinessType(event.target.value)} style={{ marginTop: 6 }} maxLength={120} placeholder="输入业务类型或业务分类编码" />
          </Col>
          <Col xs={24} md={12}>
            <Text strong>Word 报告模板（DOCX）</Text>
            <Select showSearch optionFilterProp="label" style={{ width: "100%", marginTop: 6 }}
              placeholder="选择已上传的 DOCX 模板" value={templateDocumentId}
              onChange={setTemplateDocumentId} options={docxOptions} />
          </Col>
          <Col xs={24} md={12}>
            <Text strong>字段字典（XLSX）</Text>
            <Select showSearch optionFilterProp="label" style={{ width: "100%", marginTop: 6 }}
              placeholder="选择已上传的 XLSX 字段字典" value={dictionaryDocumentId}
              onChange={setDictionaryDocumentId} options={xlsxOptions} />
          </Col>
        </Row>
        <Button type="primary" style={{ marginTop: 16 }} loading={loading}
          disabled={!projectId || !templateDocumentId || !dictionaryDocumentId}
          onClick={() => void importTemplate()}>分析并导入模板</Button>
      </Card>
      <Card title="已导入模板">
        <Table rowKey="template_id" dataSource={templates} pagination={{ pageSize: 8, showSizeChanger: false }}
          locale={{ emptyText: <Empty description="当前项目尚未导入报告模板" /> }}
          columns={[
            { title: "模板名称", dataIndex: "template_name", key: "template_name" },
            { title: "业务类型", dataIndex: "asset_category", key: "asset_category" },
            { title: "章节数", key: "sections", render: (_, item) => item.structure?.structure?.sections?.length || 0 },
            { title: "变量数", key: "variables", render: (_, item) => item.field_mapping?.mapping_count || 0 },
            { title: "已匹配", key: "mapped", render: (_, item) => <Tag color="success">{item.field_mapping?.mapped_count || 0}</Tag> },
            { title: "待补字典", key: "unmapped", render: (_, item) => <Tag color={(item.field_mapping?.unmapped_count || 0) ? "warning" : "success"}>{item.field_mapping?.unmapped_count || 0}</Tag> },
            { title: "版本", dataIndex: "version_no", key: "version_no", render: (value: number) => value ? "V" + value : "—" },
            { title: "状态", dataIndex: "status", key: "status", render: (value: string) => <Tag>{value === "draft" ? "草稿" : value}</Tag> },
          ]} scroll={{ x: 900 }} />
      </Card>
      <Card title="字段字典维护" extra={<Tag>{dictionaryFields.length} 个字段</Tag>}>
        <Paragraph type="secondary">
          字段编码是机构统一数据标准的稳定标识。新增定义会生成新版本，不覆盖既有版本；字段定义未完成专业确认前保持“待确认”。
        </Paragraph>
        <Row gutter={[8, 8]} align="middle">
          <Col xs={24} md={8}>
            <Input value={newFieldCode} onChange={(event) => setNewFieldCode(event.target.value)}
              placeholder="字段编码，例如 ASSET_FIELD_CODE" maxLength={128} />
          </Col>
          <Col xs={24} md={8}>
            <Input value={newFieldName} onChange={(event) => setNewFieldName(event.target.value)}
              placeholder="字段中文名称" maxLength={200} />
          </Col>
          <Col xs={24} md={8}>
            <Button type="primary" loading={savingField} onClick={() => void createDictionaryField()}>
              新增字段定义
            </Button>
          </Col>
        </Row>
        <Table rowKey="field_record_id" size="small" dataSource={dictionaryFields}
          pagination={{ pageSize: 6, showSizeChanger: false }}
          locale={{ emptyText: <Empty description="尚未导入或维护字段字典" /> }}
          columns={[
            { title: "字段编码", dataIndex: "field_code", key: "field_code" },
            { title: "字段名称", dataIndex: "field_name", key: "field_name" },
            { title: "系统字段名", dataIndex: "system_name", key: "system_name" },
            { title: "数据类型", dataIndex: "data_type", key: "data_type" },
            { title: "单位", dataIndex: "unit", key: "unit" },
            { title: "版本", dataIndex: "version_no", key: "version_no", render: (value: number) => "V" + value },
            { title: "确认状态", dataIndex: "confirmation_status", key: "confirmation_status",
              render: (value: string) => <Tag color={value === "confirmed" ? "success" : "warning"}>{value === "confirmed" ? "已确认" : "待确认"}</Tag> },
            { title: "操作", key: "action", render: (_, field) => (
              <Button size="small" disabled={field.confirmation_status === "confirmed"} loading={savingField}
                onClick={() => void confirmDictionaryField(field)}>专业确认</Button>
            ) },
          ]} scroll={{ x: 800 }} />
      </Card>
      <Card title="模板变量映射维护">
        <Select showSearch optionFilterProp="label" style={{ width: "100%", maxWidth: 520, marginBottom: 12 }}
          placeholder="选择需要维护的报告模板" value={selectedTemplateId}
          onChange={setSelectedTemplateId}
          options={templates.map((item) => ({ value: item.template_id, label: item.template_name + (item.version_no ? " · V" + item.version_no : "") }))} />
        {selectedTemplate ? (
          <Table
            rowKey="placeholder_key"
            size="small"
            dataSource={selectedTemplate.field_mapping?.mappings || []}
            pagination={{ pageSize: 10, showSizeChanger: false }}
            columns={[
              { title: "模板变量", dataIndex: "placeholder_key", key: "placeholder_key" },
              { title: "当前字段编码", dataIndex: "field_code", key: "field_code" },
              { title: "映射字段", key: "mapping", render: (_, item) => (
                <Select showSearch optionFilterProp="label" style={{ minWidth: 260, width: "100%" }}
                  value={item.field_code}
                  options={dictionaryFields.map((field) => ({
                    value: field.field_code,
                    label: field.field_code + " · " + field.field_name,
                  }))}
                  onChange={(value) => void saveMapping(item.placeholder_key, value)} />
              )},
              { title: "映射状态", dataIndex: "mapping_status", key: "mapping_status",
                render: (value: string) => <Tag color={value === "mapped" ? "success" : "warning"}>{value === "mapped" ? "已关联" : "待关联"}</Tag> },
              { title: "专业确认", dataIndex: "confirmation_status", key: "confirmation_status",
                render: (value: string, item) => (
                  <Select size="small" value={value} style={{ width: 110 }}
                    options={[{ value: "pending", label: "待确认" }, { value: "confirmed", label: "已确认" }]}
                    onChange={(next) => void saveMapping(item.placeholder_key, item.field_code, next)} />
                ) },
            ]}
            scroll={{ x: 900 }}
          />
        ) : <Empty description="请选择已导入的报告模板" />}
      </Card>
      <Card title="报告章节映射维护">
        <Paragraph type="secondary">
          章节编码、章节名称、所需统一字段编码和资料来源均作为模板配置保存。章节引用的字段编码必须已经存在于当前项目字段字典中。
        </Paragraph>
        {selectedTemplate ? (
          <>
            <Space style={{ marginBottom: 12 }}>
              <Button loading={validating} onClick={() => void validateSelectedTemplate()}>校验当前模板</Button>
              <Button type="primary" loading={publishing}
                disabled={!validationResult?.publishable || selectedTemplate.status === "published"}
                onClick={() => void publishSelectedTemplate()}>发布模板</Button>
              <Tag color={selectedTemplate.status === "published" ? "success" : "default"}>
                {selectedTemplate.status === "published" ? "已发布" : "草稿"}
              </Tag>
            </Space>
            {validationResult ? (
              <Card size="small" style={{ marginBottom: 12 }}>
                <Space wrap>
                  <Tag color={validationResult.error_count ? "error" : "success"}>错误 {validationResult.error_count}</Tag>
                  <Tag color={validationResult.warning_count ? "warning" : "success"}>警告 {validationResult.warning_count}</Tag>
                  <Tag color={validationResult.publishable ? "success" : "warning"}>
                    {validationResult.publishable ? "可发布" : "暂不可发布"}
                  </Tag>
                </Space>
                {[...validationResult.errors, ...validationResult.warnings].map((item, index) => (
                  <Paragraph key={item.code + index} style={{ marginBottom: 4 }}>{item.message}</Paragraph>
                ))}
              </Card>
            ) : null}
            <Table
              rowKey="chapter_code"
              size="small"
              pagination={false}
              dataSource={selectedTemplate.structure?.chapter_mappings || []}
              locale={{ emptyText: <Empty description="当前模板尚未配置章节映射" /> }}
              columns={[
                { title: "章节编码", dataIndex: "chapter_code", key: "chapter_code" },
                { title: "章节名称", dataIndex: "chapter_name", key: "chapter_name" },
                { title: "所需字段编码", dataIndex: "required_field_codes", key: "required_field_codes",
                  render: (value: string[]) => (value || []).join("、") || "未指定" },
                { title: "章节属性", dataIndex: "chapter_attribute", key: "chapter_attribute" },
              ]}
              scroll={{ x: 700 }}
            />
            <Row gutter={[8, 8]} style={{ marginTop: 16 }}>
              <Col xs={24} md={6}>
                <Input value={chapterCode} onChange={(event) => setChapterCode(event.target.value)}
                  placeholder="章节编码" maxLength={120} />
              </Col>
              <Col xs={24} md={6}>
                <Input value={chapterName} onChange={(event) => setChapterName(event.target.value)}
                  placeholder="章节名称" maxLength={300} />
              </Col>
              <Col xs={24} md={8}>
                <Input value={chapterFields} onChange={(event) => setChapterFields(event.target.value)}
                  placeholder="所需字段编码，多个用逗号分隔" />
              </Col>
              <Col xs={24} md={4}>
                <Button type="primary" block loading={savingChapter} onClick={() => void saveChapterMapping()}>
                  保存章节
                </Button>
              </Col>
            </Row>
          </>
        ) : <Empty description="请先选择已导入的报告模板" />}
      </Card>
    </Space>
  );
}
