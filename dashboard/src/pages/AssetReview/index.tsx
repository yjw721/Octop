import { useCallback, useEffect, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Empty,
  Form,
  Input,
  Modal,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import { Plus, RefreshCw } from "lucide-react";
import PageShell from "../../layouts/PageShell";
import {
  assetReviewApi,
  type AssetReviewFact,
  type AssetReviewProject,
} from "../../api/modules/assetReview";

type ProjectForm = {
  name: string;
  project_type: string;
  valuation_subject?: string;
};

type FactForm = {
  field_code: string;
  subject_key?: string;
  period_key?: string;
  value: string;
  unit?: string;
};

export default function AssetReviewPage() {
  const [projects, setProjects] = useState<AssetReviewProject[]>([]);
  const [selected, setSelected] = useState<AssetReviewProject | null>(null);
  const [facts, setFacts] = useState<AssetReviewFact[]>([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [projectModalOpen, setProjectModalOpen] = useState(false);
  const [factModalOpen, setFactModalOpen] = useState(false);
  const [projectForm] = Form.useForm<ProjectForm>();
  const [factForm] = Form.useForm<FactForm>();

  const loadProjects = useCallback(async () => {
    setLoading(true);
    try {
      const result = await assetReviewApi.listProjects();
      setProjects(result.items);
      if (selected) {
        const current = result.items.find(
          (item) => item.project_id === selected.project_id,
        );
        if (current) setSelected(current);
      }
    } catch (error) {
      message.error(error instanceof Error ? error.message : "项目列表加载失败");
    } finally {
      setLoading(false);
    }
  }, [selected]);

  const loadFacts = useCallback(async (projectId: string) => {
    try {
      const result = await assetReviewApi.listFacts(projectId);
      setFacts(result.items);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "事实列表加载失败");
    }
  }, []);

  useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  useEffect(() => {
    if (selected) void loadFacts(selected.project_id);
    else setFacts([]);
  }, [selected, loadFacts]);

  const submitProject = async (values: ProjectForm) => {
    setSaving(true);
    try {
      const result = await assetReviewApi.createProject({
        name: values.name.trim(),
        project_type: values.project_type.trim(),
        valuation_subject: values.valuation_subject?.trim() ?? "",
      });
      setProjectModalOpen(false);
      projectForm.resetFields();
      await loadProjects();
      setSelected(result.project);
      message.success("项目已创建");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "项目创建失败");
    } finally {
      setSaving(false);
    }
  };

  const submitFact = async (values: FactForm) => {
    if (!selected) return;
    setSaving(true);
    try {
      await assetReviewApi.createFact(selected.project_id, {
        field_code: values.field_code.trim(),
        subject_key: values.subject_key?.trim() ?? "",
        period_key: values.period_key?.trim() ?? "",
        value: values.value,
        unit: values.unit?.trim() ?? "",
      });
      setFactModalOpen(false);
      factForm.resetFields();
      await loadFacts(selected.project_id);
      message.success("事实记录已保存，等待专业人员确认");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "事实保存失败");
    } finally {
      setSaving(false);
    }
  };

  const reviewFact = async (
    fact: AssetReviewFact,
    decision: "confirmed" | "rejected",
  ) => {
    try {
      await assetReviewApi.reviewFact(
        fact.fact_version_id,
        decision,
        decision === "confirmed" ? "专业人员确认" : "专业人员退回",
      );
      if (selected) await loadFacts(selected.project_id);
      message.success(decision === "confirmed" ? "事实已确认" : "事实已退回");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "审核操作失败");
    }
  };

  const columns: ColumnsType<AssetReviewFact> = [
    { title: "字段编码", dataIndex: "field_code", width: 180 },
    { title: "评估对象", dataIndex: "subject_key", width: 150 },
    { title: "期间", dataIndex: "period_key", width: 130 },
    {
      title: "事实值",
      dataIndex: "value",
      render: (value: unknown, row) =>
        `${typeof value === "string" ? value : JSON.stringify(value)}${row.unit ? ` ${row.unit}` : ""}`,
    },
    {
      title: "版本",
      dataIndex: "version",
      width: 80,
      render: (value: number) => `v${value}`,
    },
    {
      title: "状态",
      dataIndex: "status",
      width: 110,
      render: (status: AssetReviewFact["status"]) => (
        <Tag color={status === "confirmed" ? "success" : status === "rejected" ? "error" : "default"}>
          {status === "confirmed" ? "已确认" : status === "rejected" ? "已退回" : "待确认"}
        </Tag>
      ),
    },
    {
      title: "操作",
      key: "actions",
      width: 180,
      render: (_, fact) =>
        fact.status === "pending" ? (
          <Space>
            <Button size="small" type="primary" onClick={() => void reviewFact(fact, "confirmed")}>
              确认
            </Button>
            <Button size="small" danger onClick={() => void reviewFact(fact, "rejected")}>
              退回
            </Button>
          </Space>
        ) : null,
    },
  ];

  return (
    <PageShell>
      <div style={{ padding: 24, maxWidth: 1440, margin: "0 auto" }}>
        <Space align="center" style={{ width: "100%", justifyContent: "space-between", marginBottom: 20 }}>
          <div>
            <Typography.Title level={3} style={{ margin: 0 }}>资产评估</Typography.Title>
            <Typography.Text type="secondary">项目资料事实管理与专业确认工作台</Typography.Text>
          </div>
          <Space>
            <Button icon={<RefreshCw size={15} />} onClick={() => void loadProjects()}>刷新</Button>
            <Button type="primary" icon={<Plus size={15} />} onClick={() => setProjectModalOpen(true)}>新建项目</Button>
          </Space>
        </Space>
        <div style={{ display: "grid", gridTemplateColumns: "minmax(260px, 340px) minmax(0, 1fr)", gap: 16 }}>
          <Card title="评估项目" loading={loading} bodyStyle={{ padding: 8 }}>
            {projects.length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无评估项目" />
            ) : (
              <Space direction="vertical" style={{ width: "100%" }} size={4}>
                {projects.map((project) => (
                  <Button
                    key={project.project_id}
                    type={selected?.project_id === project.project_id ? "primary" : "text"}
                    block
                    style={{ height: "auto", textAlign: "left", padding: "10px 12px" }}
                    onClick={() => setSelected(project)}
                  >
                    <div>
                      <div>{project.name}</div>
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        {project.project_type}
                      </Typography.Text>
                    </div>
                  </Button>
                ))}
              </Space>
            )}
          </Card>
          <Card
            title={selected ? selected.name : "项目事实"}
            extra={selected ? <Button icon={<Plus size={14} />} onClick={() => setFactModalOpen(true)}>新增事实</Button> : null}
          >
            {!selected ? (
              <Empty description="请先选择或创建一个评估项目" />
            ) : (
              <>
                <Alert
                  type="info"
                  showIcon
                  style={{ marginBottom: 16 }}
                  message="新建事实默认为待确认状态；只有经专业人员确认的事实才能进入报告生成数据。"
                />
                <Table
                  rowKey="fact_version_id"
                  size="small"
                  columns={columns}
                  dataSource={facts}
                  pagination={{ pageSize: 10 }}
                  scroll={{ x: 900 }}
                />
              </>
            )}
          </Card>
        </div>
      </div>
      <Modal
        title="新建评估项目"
        open={projectModalOpen}
        onCancel={() => setProjectModalOpen(false)}
        onOk={() => projectForm.submit()}
        confirmLoading={saving}
        destroyOnClose
      >
        <Form form={projectForm} layout="vertical" onFinish={submitProject}>
          <Form.Item name="name" label="项目名称" rules={[{ required: true, whitespace: true }]}>
            <Input maxLength={200} />
          </Form.Item>
          <Form.Item name="project_type" label="项目类型编码" rules={[{ required: true, whitespace: true }]}>
            <Input maxLength={100} placeholder="例如 goodwill_impairment" />
          </Form.Item>
          <Form.Item name="valuation_subject" label="评估对象">
            <Input maxLength={500} />
          </Form.Item>
        </Form>
      </Modal>
      <Modal
        title="新增项目事实"
        open={factModalOpen}
        onCancel={() => setFactModalOpen(false)}
        onOk={() => factForm.submit()}
        confirmLoading={saving}
        destroyOnClose
      >
        <Form form={factForm} layout="vertical" onFinish={submitFact}>
          <Form.Item name="field_code" label="字段编码" rules={[{ required: true, whitespace: true }]}>
            <Input maxLength={128} placeholder="使用机构确认的字段编码" />
          </Form.Item>
          <Form.Item name="subject_key" label="对象标识"><Input maxLength={256} /></Form.Item>
          <Form.Item name="period_key" label="期间"><Input maxLength={128} /></Form.Item>
          <Form.Item name="value" label="事实值" rules={[{ required: true, whitespace: true }]}>
            <Input.TextArea rows={2} />
          </Form.Item>
          <Form.Item name="unit" label="单位"><Input maxLength={64} /></Form.Item>
        </Form>
      </Modal>
    </PageShell>
  );
}
