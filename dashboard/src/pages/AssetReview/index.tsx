import { useCallback, useEffect, useState } from "react";
import {
  AuditOutlined,
  FileSearchOutlined,
  FileTextOutlined,
  FolderOpenOutlined,
  SafetyCertificateOutlined,
} from "@ant-design/icons";
import {
  Button,
  Card,
  Col,
  DatePicker,
  Empty,
  Form,
  Input,
  Modal,
  Row,
  Space,
  Statistic,
  Table,
  Tag,
  Typography,
  message,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import { useLocation, useNavigate } from "react-router-dom";
import {
  assetReviewApi,
  type AssetReviewProject,
  type AssetReviewProjectWrite,
} from "../../api/modules/assetReview";

const { Title, Paragraph, Text } = Typography;

const sections = [
  { key: "overview", label: "工作台", icon: <FolderOpenOutlined />, path: "/asset-review" },
  { key: "projects", label: "评估项目", icon: <FolderOpenOutlined />, path: "/asset-review/projects" },
  { key: "writing", label: "报告编写", icon: <FileTextOutlined />, path: "/asset-review/writing" },
  { key: "review", label: "报告审核", icon: <AuditOutlined />, path: "/asset-review/review" },
  { key: "rectification", label: "问题整改", icon: <SafetyCertificateOutlined />, path: "/asset-review/rectification" },
  { key: "templates", label: "报告模板", icon: <FileTextOutlined />, path: "/asset-review/templates" },
  { key: "rules", label: "专业规则", icon: <FileSearchOutlined />, path: "/asset-review/rules" },
];

const descriptions: Record<string, string> = {
  writing: "围绕项目资料、报告模板和字段映射开展报告编制。",
  review: "按审核任务、专业规则和报告版本组织审核工作。",
  rectification: "跟踪审核问题、责任分配、修改说明和复核结果。",
  templates: "管理报告模板版本、字段映射、适用范围和发布状态。",
  rules: "维护可版本化的资产评估专业规则与审核规则。",
};

const statusLabels: Record<string, string> = {
  draft: "草稿",
  in_progress: "进行中",
  completed: "已完成",
  archived: "已归档",
};

function formatTimestamp(value: number): string {
  return value ? new Date(value * 1000).toLocaleString() : "—";
}

export default function AssetReviewPage() {
  const location = useLocation();
  const navigate = useNavigate();
  const active = sections.find((item) => item.path === location.pathname)?.key ?? "overview";
  const current = sections.find((item) => item.key === active);
  const [projects, setProjects] = useState<AssetReviewProject[]>([]);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [form] = Form.useForm<AssetReviewProjectWrite>();

  const loadProjects = useCallback(async () => {
    setLoading(true);
    try {
      setProjects(await assetReviewApi.listProjects());
    } catch {
      message.error("评估项目加载失败，请检查登录状态和模块权限");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (active === "projects") void loadProjects();
  }, [active, loadProjects]);

  const createProject = async (values: AssetReviewProjectWrite) => {
    setCreating(true);
    try {
      await assetReviewApi.createProject(values);
      message.success("评估项目创建成功");
      setModalOpen(false);
      form.resetFields();
      await loadProjects();
    } catch {
      message.error("项目创建失败，请检查项目编号是否重复");
    } finally {
      setCreating(false);
    }
  };

  const columns: ColumnsType<AssetReviewProject> = [
    {
      title: "项目名称",
      dataIndex: "name",
      key: "name",
      render: (value: string, record) => (
        <Space direction="vertical" size={0}>
          <Text strong>{value}</Text>
          <Text type="secondary" style={{ fontSize: 12 }}>{record.appraised_entity_name || "未填写被评估单位"}</Text>
        </Space>
      ),
    },
    { title: "项目编号", dataIndex: "project_code", key: "project_code", render: (value) => value || "—" },
    { title: "评估类型", dataIndex: "valuation_type", key: "valuation_type", render: (value) => value || "—" },
    {
      title: "项目状态",
      dataIndex: "status",
      key: "status",
      render: (value: string) => <Tag color={value === "in_progress" ? "processing" : "default"}>{statusLabels[value] || value}</Tag>,
    },
    { title: "我的角色", dataIndex: "member_role", key: "member_role" },
    { title: "最近更新", dataIndex: "updated_at", key: "updated_at", render: formatTimestamp },
  ];

  return (
    <div style={{ minHeight: "100%", padding: 24, background: "var(--ant-color-bg-layout, #f5f7fa)" }}>
      <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 16, marginBottom: 20 }}>
        <div>
          <Space align="center">
            <AuditOutlined style={{ fontSize: 24 }} />
            <Title level={3} style={{ margin: 0 }}>资产评估审核</Title>
          </Space>
          <Paragraph type="secondary" style={{ margin: "8px 0 0" }}>
            资产评估报告书写与审核一体化工作台
          </Paragraph>
        </div>
        <Text type="secondary">嵌入式业务应用 · OCTOP</Text>
      </div>

      <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginBottom: 20 }}>
        {sections.map((item) => (
          <Button
            key={item.key}
            type={active === item.key ? "primary" : "default"}
            icon={item.icon}
            onClick={() => navigate(item.path)}
          >
            {item.label}
          </Button>
        ))}
      </div>

      {active === "overview" ? (
        <>
          <Row gutter={[16, 16]}>
            <Col xs={24} sm={12} xl={6}><Card><Statistic title="进行中项目" value="—" /></Card></Col>
            <Col xs={24} sm={12} xl={6}><Card><Statistic title="待编写报告" value="—" /></Card></Col>
            <Col xs={24} sm={12} xl={6}><Card><Statistic title="待审核任务" value="—" /></Card></Col>
            <Col xs={24} sm={12} xl={6}><Card><Statistic title="待整改问题" value="—" /></Card></Col>
          </Row>
          <Card style={{ marginTop: 16 }}>
            <Title level={5}>业务流程</Title>
            <Paragraph type="secondary" style={{ marginBottom: 0 }}>
              报告编写 → 初稿完善 → 报送审核 → 审核问题修改或答复 → 审核定稿 → 出具报告
            </Paragraph>
          </Card>
        </>
      ) : active === "projects" ? (
        <Card
          title="评估项目"
          extra={<Button type="primary" onClick={() => setModalOpen(true)}>新建项目</Button>}
        >
          <Table
            rowKey="project_id"
            columns={columns}
            dataSource={projects}
            loading={loading}
            pagination={{ pageSize: 10, showSizeChanger: false }}
            locale={{ emptyText: <Empty description="暂无评估项目，点击“新建项目”创建第一个项目" /> }}
            scroll={{ x: 900 }}
          />
        </Card>
      ) : (
        <Card>
          <Title level={4}>{current?.label}</Title>
          <Paragraph type="secondary">{descriptions[active]}</Paragraph>
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="该业务模块正在建设中" />
        </Card>
      )}

      <Modal
        title="新建评估项目"
        open={modalOpen}
        onCancel={() => setModalOpen(false)}
        onOk={() => form.submit()}
        confirmLoading={creating}
        destroyOnClose
      >
        <Form form={form} layout="vertical" onFinish={createProject}>
          <Form.Item name="name" label="项目名称" rules={[{ required: true, min: 2, max: 200, message: "请输入 2–200 个字符的项目名称" }]}>
            <Input maxLength={200} placeholder="例如：某制造企业股东全部权益价值评估" />
          </Form.Item>
          <Form.Item name="project_code" label="项目编号">
            <Input maxLength={80} placeholder="机构内部项目编号（可选）" />
          </Form.Item>
          <Form.Item name="valuation_purpose" label="评估目的">
            <Input maxLength={200} placeholder="例如：股权转让、资产收购" />
          </Form.Item>
          <Form.Item name="valuation_type" label="评估类型">
            <Input maxLength={120} placeholder="例如：企业价值、单项资产" />
          </Form.Item>
          <Form.Item name="client_name" label="委托人">
            <Input maxLength={200} />
          </Form.Item>
          <Form.Item name="appraised_entity_name" label="被评估单位">
            <Input maxLength={200} />
          </Form.Item>
          <Form.Item name="benchmark_date" label="评估基准日">
            <Input placeholder="YYYY-MM-DD" />
          </Form.Item>
          <Form.Item name="description" label="项目说明">
            <Input.TextArea rows={3} maxLength={4000} />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}
