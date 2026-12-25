import { Card, Col, Empty, Row, Space, Statistic, Typography } from "antd";
import {
  AuditOutlined,
  FileSearchOutlined,
  FileTextOutlined,
  FolderOpenOutlined,
  SafetyCertificateOutlined,
} from "@ant-design/icons";
import { useLocation, useNavigate } from "react-router-dom";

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
  projects: "统一管理评估项目、项目成员、业务阶段及项目资料。",
  writing: "围绕项目资料、报告模板和字段映射开展报告编制。",
  review: "按审核任务、专业规则和报告版本组织审核工作。",
  rectification: "跟踪审核问题、责任分配、修改说明和复核结果。",
  templates: "管理报告模板版本、字段映射、适用范围和发布状态。",
  rules: "维护可版本化的资产评估专业规则与审核规则。",
};

export default function AssetReviewPage() {
  const location = useLocation();
  const navigate = useNavigate();
  const active = sections.find((item) => item.path === location.pathname)?.key ?? "overview";
  const current = sections.find((item) => item.key === active);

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
          <button
            key={item.key}
            type="button"
            onClick={() => navigate(item.path)}
            style={{
              display: "inline-flex",
              alignItems: "center",
              gap: 8,
              padding: "9px 14px",
              borderRadius: 8,
              border: active === item.key ? "1px solid #1677ff" : "1px solid var(--ant-color-border, #d9d9d9)",
              color: active === item.key ? "#1677ff" : "inherit",
              background: active === item.key ? "var(--ant-color-primary-bg, #e6f4ff)" : "var(--ant-color-bg-container, #fff)",
              cursor: "pointer",
            }}
          >
            {item.icon}{item.label}
          </button>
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
          <Card style={{ marginTop: 16 }}>
            <Title level={5}>模块建设状态</Title>
            <Paragraph type="secondary">
              当前提交建立原生侧边栏入口、应用路由和业务工作台骨架。项目、文档、模板、审核任务等业务数据接口将在后续开发阶段接入。
            </Paragraph>
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无业务数据；完成业务模块接入后将在此展示" />
          </Card>
        </>
      ) : (
        <Card>
          <Title level={4}>{current?.label}</Title>
          <Paragraph type="secondary">{descriptions[active]}</Paragraph>
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="该业务模块尚未接入数据服务" />
        </Card>
      )}
    </div>
  );
}
