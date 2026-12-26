import { useCallback, useEffect, useState } from "react";
import {
  Button,
  Card,
  Popconfirm,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import {
  assetReviewApi,
  type AssetReviewProjectMember,
  type AssetReviewProjectMemberEvent,
  type AssetReviewProjectRole,
} from "../../api/modules/assetReview";

type Props = { projectId: string; canManage: boolean };

const roleOptions: Array<{
  value: Exclude<AssetReviewProjectRole, "project_owner">;
  label: string;
}> = [
  { value: "preparer", label: "报告编写人" },
  { value: "professional_reviewer", label: "专业审核人" },
  { value: "independent_reviewer", label: "独立审核人" },
  { value: "viewer", label: "只读人员" },
];

const roleLabels: Record<AssetReviewProjectRole, string> = {
  project_owner: "项目负责人",
  preparer: "报告编写人",
  professional_reviewer: "专业审核人",
  independent_reviewer: "独立审核人",
  viewer: "只读人员",
};

export default function ProjectMembersPanel({ projectId, canManage }: Props) {
  const [members, setMembers] = useState<AssetReviewProjectMember[]>([]);
  const [events, setEvents] = useState<AssetReviewProjectMemberEvent[]>([]);
  const [userId, setUserId] = useState<number | undefined>(undefined);
  const [userOptions, setUserOptions] = useState<Array<{ value: number; label: string }>>([]);
  const [searchingUsers, setSearchingUsers] = useState(false);
  const [role, setRole] = useState<Exclude<AssetReviewProjectRole, "project_owner">>("preparer");
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [memberResult, eventResult] = await Promise.all([
        assetReviewApi.listProjectMembers(projectId),
        assetReviewApi.listProjectMemberEvents(projectId),
      ]);
      setMembers(memberResult.items);
      setEvents(eventResult.items);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "项目成员加载失败");
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  const addMember = async () => {
    if (!userId || userId <= 0) {
      message.warning("请先检索并选择一个有效用户。");
      return;
    }
    setSaving(true);
    try {
      await assetReviewApi.addProjectMember(projectId, { user_id: userId, role });
      setUserId(undefined);
      setUserOptions([]);
      await load();
      message.success("项目成员已添加");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "添加项目成员失败");
    } finally {
      setSaving(false);
    }
  };

  const changeRole = async (member: AssetReviewProjectMember, nextRole: string) => {
    if (member.role === "project_owner") return;
    setSaving(true);
    try {
      await assetReviewApi.updateProjectMemberRole(
        projectId,
        member.user_id,
        nextRole as Exclude<AssetReviewProjectRole, "project_owner">,
      );
      await load();
      message.success("成员角色已更新");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "更新成员角色失败");
    } finally {
      setSaving(false);
    }
  };

  const removeMember = async (member: AssetReviewProjectMember) => {
    setSaving(true);
    try {
      await assetReviewApi.removeProjectMember(projectId, member.user_id);
      await load();
      message.success("项目成员已移除");
    } catch (error) {
      message.error(error instanceof Error ? error.message : "移除项目成员失败");
    } finally {
      setSaving(false);
    }
  };

  const columns: ColumnsType<AssetReviewProjectMember> = [
    {
      title: "成员",
      key: "member",
      render: (_, item) => (
        <Space direction="vertical" size={0}>
          <Typography.Text strong>{item.display_name || item.username || `用户 ${item.user_id}`}</Typography.Text>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            ID: {item.user_id}{item.email ? ` · ${item.email}` : ""}
          </Typography.Text>
        </Space>
      ),
    },
    {
      title: "项目角色",
      dataIndex: "role",
      width: 180,
      render: (value: AssetReviewProjectRole, item) =>
        value === "project_owner" || !canManage ? (
          <Tag color={value === "project_owner" ? "blue" : "default"}>
            {roleLabels[value]}
          </Tag>
        ) : (
          <Select
            size="small"
            value={value}
            options={roleOptions}
            disabled={saving}
            style={{ width: 150 }}
            onChange={(next) => void changeRole(item, next)}
          />
        ),
    },
    {
      title: "加入时间",
      dataIndex: "created_at",
      width: 170,
      render: (value: number) => new Date(value * 1000).toLocaleString(),
    },
    {
      title: "操作",
      key: "actions",
      width: 90,
      render: (_, item) =>
        item.role === "project_owner" || !canManage ? null : (
          <Popconfirm
            title="确定移除该项目成员？"
            description="移除后，该用户将无法继续访问本项目。"
            onConfirm={() => void removeMember(item)}
          >
            <Button danger size="small" type="link" disabled={saving}>移除</Button>
          </Popconfirm>
        ),
    },
  ];

  return (
    <Card
      title="项目成员与权限"
      size="small"
      style={{ marginBottom: 16 }}
      extra={<Button size="small" onClick={() => void load()} loading={loading}>刷新</Button>}
    >
      {canManage ? (
        <>
          <Space wrap style={{ marginBottom: 12 }}>
            <Select
              showSearch
              filterOption={false}
              value={userId}
              placeholder="搜索姓名、账号或邮箱"
              notFoundContent={searchingUsers ? "搜索中…" : "输入至少 2 个字符检索用户"}
              onSearch={(query) => {
                if (query.trim().length < 2) { setUserOptions([]); return; }
                setSearchingUsers(true);
                void assetReviewApi.searchProjectUserDirectory(projectId, query)
                  .then((result) => setUserOptions(result.items.map((item) => ({
                    value: item.user_id,
                    label:
                      (item.display_name || item.username) +
                      " · " + item.username +
                      " · ID " + item.user_id +
                      (item.email ? " · " + item.email : ""),
                  }))))
                  .catch((error) => message.error(error instanceof Error ? error.message : "用户检索失败"))
                  .finally(() => setSearchingUsers(false));
              }}
              onChange={setUserId}
              options={userOptions}
              loading={searchingUsers}
              style={{ width: 320 }}
            />
            <Select
              value={role}
              options={roleOptions}
              onChange={(value: Exclude<AssetReviewProjectRole, "project_owner">) => setRole(value)}
              style={{ width: 170 }}
            />
            <Button type="primary" onClick={() => void addMember()} loading={saving}>
              添加成员
            </Button>
          </Space>
          <Typography.Paragraph type="secondary" style={{ marginBottom: 8 }}>
            仅检索启用状态的 OCTOP 账号；已加入本项目的成员不会重复显示。每次最多返回 20 条匹配结果。
          </Typography.Paragraph>
        </>
      ) : null}
      <Table
        rowKey="user_id"
        size="small"
        loading={loading}
        columns={columns}
        dataSource={members}
        pagination={false}
        locale={{ emptyText: "暂无项目成员" }}
      />
      <Typography.Title level={5} style={{ marginTop: 20 }}>成员变更记录</Typography.Title>
      <Table
        rowKey="event_id"
        size="small"
        dataSource={events}
        pagination={{ pageSize: 5 }}
        columns={[
          { title: "操作", dataIndex: "action", width: 100, render: (value: string) => ({
            added: "添加成员",
            role_changed: "调整角色",
            removed: "移除成员",
          }[value] || value) },
          { title: "用户 ID", dataIndex: "user_id", width: 90 },
          { title: "角色变化", key: "role", render: (_, item) =>
            item.action === "role_changed"
              ? `${roleLabels[item.from_role as AssetReviewProjectRole] || item.from_role} → ${roleLabels[item.to_role as AssetReviewProjectRole] || item.to_role}`
              : roleLabels[(item.to_role || item.from_role) as AssetReviewProjectRole] || item.to_role || item.from_role || "—" },
          { title: "操作人", dataIndex: "actor_user_id", width: 90 },
          { title: "时间", dataIndex: "created_at", render: (value: number) => new Date(value * 1000).toLocaleString() },
        ]}
        locale={{ emptyText: "暂无成员变更记录" }}
      />
    </Card>
  );
}
