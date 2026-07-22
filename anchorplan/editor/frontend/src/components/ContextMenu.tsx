// Right-click context menu for candidate markers (Columns and Manual
// Mount Points in v1). Opens on canvas right-click → setOpenContextMenu
// in the store. Closes on Esc, on any document click outside the menu,
// or after an action is taken.

import { useEffect, useRef } from "react";
import { candidateIdFor, useEditorStore } from "../store";
import { BRAND, FONT } from "../theme";

const MENU_WIDTH = 180;

export function ContextMenu() {
  const menu = useEditorStore((s) => s.contextMenu);
  const close = useEditorStore((s) => s.closeContextMenu);
  const site = useEditorStore((s) => s.siteModel);
  const toggleForce = useEditorStore((s) => s.toggleForceCandidate);
  const toggleBan = useEditorStore((s) => s.toggleBanCandidate);
  const toggleLock = useEditorStore((s) => s.toggleLockCandidate);
  const clearFlags = useEditorStore((s) => s.clearCandidateFlags);
  const deleteObject = useEditorStore((s) => s.deleteObject);

  const containerRef = useRef<HTMLDivElement>(null);

  // Click-outside / Esc to close
  useEffect(() => {
    if (!menu) return;
    const onClick = (e: MouseEvent) => {
      if (
        containerRef.current &&
        !containerRef.current.contains(e.target as Node)
      ) {
        close();
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
    };
    // Defer so the same right-click that opened the menu doesn't immediately
    // close it via the listener.
    const timer = setTimeout(() => {
      document.addEventListener("mousedown", onClick);
      document.addEventListener("contextmenu", onClick);
    }, 0);
    document.addEventListener("keydown", onKey);
    return () => {
      clearTimeout(timer);
      document.removeEventListener("mousedown", onClick);
      document.removeEventListener("contextmenu", onClick);
      document.removeEventListener("keydown", onKey);
    };
  }, [menu, close]);

  if (!menu || !site) return null;

  const candidateId = candidateIdFor(menu.type, menu.objectId);
  const c = site.constraints;
  const isForced = c.forced_candidate_ids.includes(candidateId);
  const isBanned = c.banned_candidate_ids.includes(candidateId);
  const isLocked = c.locked_anchor_ids.includes(candidateId);
  const hasAnyFlag = isForced || isBanned || isLocked;

  const items: {
    label: string;
    onClick: () => void;
    active?: boolean;
    danger?: boolean;
    disabled?: boolean;
  }[] = [
    {
      label: isForced ? "✓ Forced (click to clear)" : "Force include",
      active: isForced,
      onClick: () => {
        toggleForce(candidateId);
        close();
      },
    },
    {
      label: isBanned ? "✓ Banned (click to clear)" : "Ban",
      active: isBanned,
      onClick: () => {
        toggleBan(candidateId);
        close();
      },
    },
    {
      label: isLocked ? "✓ Locked (click to clear)" : "Lock position",
      active: isLocked,
      onClick: () => {
        toggleLock(candidateId);
        close();
      },
    },
    {
      label: "Clear all flags",
      disabled: !hasAnyFlag,
      onClick: () => {
        clearFlags(candidateId);
        close();
      },
    },
    {
      label: "Delete",
      danger: true,
      onClick: () => {
        deleteObject(menu.type, menu.objectId);
        close();
      },
    },
  ];

  return (
    <div
      ref={containerRef}
      style={{
        position: "fixed",
        left: menu.x,
        top: menu.y,
        width: MENU_WIDTH,
        background: BRAND.charcoal,
        border: `1px solid ${BRAND.border}`,
        borderTop: `2px solid ${BRAND.gold}`,
        borderRadius: 4,
        boxShadow: "0 8px 24px rgba(0,0,0,0.55)",
        zIndex: 200,
        fontFamily: FONT.body,
        fontSize: 13,
      }}
      onContextMenu={(e) => e.preventDefault()}
    >
      <div
        style={{
          padding: "6px 10px",
          fontSize: 11,
          color: BRAND.grayMid,
          borderBottom: `1px solid ${BRAND.border}`,
        }}
      >
        {menu.type === "column" ? "Column" : "Manual mount"} • {menu.objectId}
      </div>
      {items.map((item, i) => (
        <button
          key={i}
          onClick={item.disabled ? undefined : item.onClick}
          disabled={item.disabled}
          style={{
            display: "block",
            width: "100%",
            padding: "6px 10px",
            textAlign: "left",
            background: "transparent",
            border: "none",
            cursor: item.disabled ? "default" : "pointer",
            color: item.disabled
              ? BRAND.grayDim
              : item.danger
              ? BRAND.danger
              : item.active
              ? BRAND.gold
              : BRAND.white,
            fontSize: 13,
          }}
          onMouseEnter={(e) => {
            if (!item.disabled) {
              (e.target as HTMLElement).style.background = BRAND.surface;
            }
          }}
          onMouseLeave={(e) => {
            (e.target as HTMLElement).style.background = "transparent";
          }}
        >
          {item.label}
        </button>
      ))}
    </div>
  );
}
