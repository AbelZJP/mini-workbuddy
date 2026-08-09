import { useEffect, useMemo, useState } from "react";
import type { Delivery, DeliveryItem } from "../../app/types";

function workspaceFileUrl(workspaceId: string, path: string) {
  return `/api/workspaces/${encodeURIComponent(workspaceId)}/files/${path
    .split("/")
    .map((part) => encodeURIComponent(part))
    .join("/")}`;
}

function formatSize(size: number) {
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

function previewLabel(item: DeliveryItem) {
  const kind = item.preview_kind === "office" ? item.artifact_type : item.preview_kind;
  return `${kind.toUpperCase()} · ${formatSize(item.size)}`;
}

function Preview({ item, workspaceId, previewPath }: {
  item: DeliveryItem;
  workspaceId: string;
  previewPath: string;
}) {
  const source = workspaceFileUrl(workspaceId, previewPath || item.path);
  if (item.preview_kind === "image")
    return <img className="delivery-preview-image" src={source} alt={item.name} />;
  if (item.preview_kind === "video")
    return <video className="delivery-preview-media" src={source} controls />;
  if (item.preview_kind === "audio")
    return <audio className="delivery-preview-audio" src={source} controls />;
  if (item.preview_kind === "pdf" || (item.preview_kind === "office" && previewPath)) {
    if (previewPath.endsWith(".jpg") || previewPath.endsWith(".jpeg") || previewPath.endsWith(".png"))
      return <img className="delivery-preview-image" src={source} alt={`${item.name} 预览`} />;
    return <iframe className="delivery-preview-pdf" src={source} title={`${item.name} 预览`} />;
  }
  return (
    <div className="delivery-preview-unavailable">
      <span>◇</span>
      <b>此文件暂不支持内嵌预览</b>
      <small>你仍可下载原始文件查看。</small>
    </div>
  );
}

export function DeliveryDrawer({
  delivery,
  workspaceId,
}: {
  delivery: Delivery | null;
  workspaceId: string;
}) {
  const [open, setOpen] = useState(false);
  const [selectedId, setSelectedId] = useState("");
  const [selectedPreview, setSelectedPreview] = useState("");
  const selected = useMemo(
    () => delivery?.items.find((item) => item.id === selectedId) || delivery?.items[0],
    [delivery, selectedId],
  );

  useEffect(() => {
    if (!delivery) {
      setOpen(false);
      setSelectedId("");
      return;
    }
    setOpen(true);
    setSelectedId(delivery.items[0]?.id || "");
    setSelectedPreview("");
  }, [delivery?.id]);

  if (!delivery) return null;
  const previewPath = selectedPreview || selected?.preview_path || "";

  return (
    <>
      <button
        className="delivery-launcher"
        type="button"
        onClick={() => setOpen(true)}
        aria-label={`打开交付，共 ${delivery.items.length} 项`}
      >
        <span>交付</span>
        <b>{delivery.items.length}</b>
      </button>
      {open && (
        <aside className="delivery-drawer" aria-label="任务交付">
          <header className="delivery-drawer-header">
            <div>
              <span className="eyebrow">TASK DELIVERY</span>
              <h2>本次交付</h2>
            </div>
            <button type="button" onClick={() => setOpen(false)} aria-label="关闭交付抽屉">×</button>
          </header>
          {delivery.summary && <p className="delivery-summary">{delivery.summary}</p>}
          {delivery.source === "fallback" && (
            <p className="delivery-fallback">Agent 未显式交付，已自动汇总本轮成果。</p>
          )}
          {selected && (
            <section className="delivery-main">
              <div className="delivery-main-title">
                <span>{selected.is_primary ? "主成果" : "当前查看"}</span>
                <a href={workspaceFileUrl(workspaceId, selected.path)} download={selected.name}>下载原文件</a>
              </div>
              <Preview item={selected} workspaceId={workspaceId} previewPath={previewPath} />
              {selected.preview_kind === "office" && selected.preview_paths?.length ? (
                <div className="delivery-thumbnails" aria-label="Office 页面缩略图">
                  {selected.preview_paths.map((path, index) => (
                    <button
                      key={path}
                      type="button"
                      className={previewPath === path ? "active" : ""}
                      onClick={() => setSelectedPreview(path)}
                    >
                      <img src={workspaceFileUrl(workspaceId, path)} alt={`第 ${index + 1} 页`} />
                      <small>{index + 1}</small>
                    </button>
                  ))}
                </div>
              ) : null}
              {selected.preview_error && <p className="delivery-preview-error">{selected.preview_error}</p>}
              <h3>{selected.name}</h3>
              <p className="delivery-file-meta">{previewLabel(selected)} · {selected.path}</p>
              {selected.description && <p className="delivery-description">{selected.description}</p>}
            </section>
          )}
          <section className="delivery-items" aria-label="全部交付文件">
            <h3>全部成果 <span>{delivery.items.length}</span></h3>
            {delivery.items.map((item) => (
              <article key={item.id} className={`delivery-card ${item.id === selected?.id ? "active" : ""}`}>
                <button
                  className="delivery-card-select"
                  type="button"
                  onClick={() => {
                    setSelectedId(item.id);
                    setSelectedPreview("");
                  }}
                >
                  <span className="delivery-file-icon">{item.artifact_type.slice(0, 3).toUpperCase()}</span>
                  <span>
                    <b>{item.name}</b>
                    <small>{item.is_primary ? "主成果 · " : ""}{previewLabel(item)}</small>
                    {item.description && <em>{item.description}</em>}
                  </span>
                </button>
                <a href={workspaceFileUrl(workspaceId, item.path)} download={item.name} title={`下载 ${item.name}`}>↓</a>
              </article>
            ))}
          </section>
        </aside>
      )}
    </>
  );
}
