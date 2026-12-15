import base64
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from urllib.parse import quote, unquote, urlparse
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import tkinter as tk
from tkinter import filedialog
from PIL import Image, ImageTk
from tkinter import ttk, messagebox, font


APP_VERSION = "1.2.0"
GITHUB_OWNER = "H-ZHOWEI"
GITHUB_REPO = "miaoshucangji"
GITHUB_BRANCH = "main"
UPDATE_MANIFEST_URLS = [
    f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/contents/version.json?ref={GITHUB_BRANCH}",
    f"https://raw.githubusercontent.com/{GITHUB_OWNER}/{GITHUB_REPO}/refs/heads/{GITHUB_BRANCH}/version.json",
    f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/raw/refs/heads/{GITHUB_BRANCH}/version.json",
]
INVENTORY_FIELDS = [
    "id", "code", "name", "spec", "quantity", "company", "last_updated",
    "category", "purchase_link", "unit", "location",
]
RECORD_FIELDS = [
    "id", "type", "item_id", "code", "name", "spec", "quantity", "company",
    "department", "recipient", "date", "operation_date", "notes", "image_path",
]


class InventoryApp:
    def __init__(self, root):
        self.root = root
        self.root.title("喵数仓记 - 仓库库存管理系统")
        self.root.configure(bg="#f0f2f5")

        # 数据始终以程序所在目录为基准，避免从不同工作目录启动时读错数据。
        if getattr(sys, "frozen", False):
            self.app_dir = os.path.dirname(os.path.abspath(sys.executable))
        else:
            self.app_dir = os.path.dirname(os.path.abspath(__file__))
        self.data_dir = self.app_dir
        self.inventory_path = os.path.join(self.data_dir, "inventory.csv")
        self.records_path = os.path.join(self.data_dir, "records.csv")
        self.images_dir = os.path.join(self.data_dir, "record_images")
        self.backup_dir = os.path.join(self.data_dir, "backups")
        self.settings_path = os.path.join(self.data_dir, "app_settings.json")
        self.settings = self.load_settings()
        self.update_info = None
        self.update_source = ""
        self.update_banner = None
        self._loading = False

        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        win_w = min(1200, max(900, screen_w - 80))
        win_h = min(760, max(620, screen_h - 100))
        self.root.geometry(f"{win_w}x{win_h}")
        self.root.minsize(900, 600)

        try:
            self.root.iconbitmap(os.path.join(self.app_dir, "application-note.ico"))
        except Exception:
            pass

        # 创建自定义字体
        self.title_font = font.Font(family="微软雅黑", size=24, weight="bold")
        self.subtitle_font = font.Font(family="微软雅黑", size=12)
        self.button_font = font.Font(family="微软雅黑", size=12, weight="bold")
        self.label_font = font.Font(family="微软雅黑", size=11)
        self.entry_font = font.Font(family="微软雅黑", size=12)
        self.stat_font = font.Font(family="微软雅黑", size=24, weight="bold")
        self.stat_label_font = font.Font(family="微软雅黑", size=12)
        self.table_header_font = font.Font(family="微软雅黑", size=12, weight="bold")
        self.table_font = font.Font(family="微软雅黑", size=11)

        # 初始化数据
        self.inventory = []
        self.records = []
        self.grouped_inventory = []  # 用于存储分组后的数据
        self.load_data()
        self.group_items()  # 初始分组

        # 创建UI
        self.create_header()
        self.create_stats()
        self.create_inventory_table()
        self.create_footer()

        self.update_stats()
        self.root.after(800, lambda: self.check_update(silent=True))

    def load_settings(self):
        try:
            if os.path.exists(self.settings_path):
                with open(self.settings_path, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception:
            pass
        return {}

    def save_settings(self):
        tmp = self.settings_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.settings, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.settings_path)

    @staticmethod
    def safe_int(value, default=0):
        try:
            return int(str(value).strip())
        except (TypeError, ValueError):
            return default

    @staticmethod
    def date_key(value):
        try:
            return datetime.strptime(str(value), "%Y-%m-%d")
        except (TypeError, ValueError):
            return datetime.min

    def normalize_item(self, row):
        row = dict(row)
        row["id"] = str(row.get("id", "")).strip()
        row["code"] = str(row.get("code", "") or "").strip()
        row["name"] = str(row.get("name", "") or "").strip()
        row["spec"] = str(row.get("spec", "") or "").strip()
        row["company"] = str(row.get("company", "") or "").strip()
        row["quantity"] = self.safe_int(row.get("quantity", 0), 0)
        row["last_updated"] = str(row.get("last_updated", "") or "")
        row["category"] = str(row.get("category", "") or "非月度采购物品")
        row["purchase_link"] = str(row.get("purchase_link", "") or "").strip()
        row.pop("min_stock", None)
        row["unit"] = str(row.get("unit", "") or "件").strip() or "件"
        row["location"] = str(row.get("location", "") or "").strip()
        return row

    def normalize_record(self, row):
        row = dict(row)
        row["id"] = str(row.get("id", "")).strip()
        row["type"] = str(row.get("type", "") or "update").strip()
        row["item_id"] = str(row.get("item_id", "") or "").strip()
        row["quantity"] = self.safe_int(row.get("quantity", 0), 0)
        row["operation_date"] = str(row.get("operation_date", "") or row.get("date", "") or "")
        row["date"] = str(row.get("date", "") or row.get("operation_date", "") or "")
        for key in ("code", "name", "spec", "company", "department", "recipient", "notes", "image_path"):
            row[key] = str(row.get(key, "") or "")
        return row

    def _read_csv(self, path, default_fields):
        if not os.path.exists(path):
            return []
        with open(path, "r", newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            if reader.fieldnames is None:
                return []
            return [dict(row) for row in reader]

    def _preserve_bad_file(self, path):
        if not os.path.exists(path):
            return
        os.makedirs(self.backup_dir, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        shutil.copy2(path, os.path.join(self.backup_dir, f"异常文件_{os.path.basename(path)}_{stamp}"))

    def load_data(self):
        """加载库存和记录数据，兼容旧版 CSV。"""
        self.inventory = []
        self.records = []
        warnings = []
        try:
            self.inventory = [self.normalize_item(r) for r in self._read_csv(self.inventory_path, INVENTORY_FIELDS)]
        except Exception as exc:
            self._preserve_bad_file(self.inventory_path)
            warnings.append(f"库存文件读取失败，已保留异常文件备份：{exc}")
        try:
            self.records = [self.normalize_record(r) for r in self._read_csv(self.records_path, RECORD_FIELDS)]
            self.records.sort(key=lambda x: (self.date_key(x.get("operation_date")), self.safe_int(x.get("id"))), reverse=True)
        except Exception as exc:
            self._preserve_bad_file(self.records_path)
            warnings.append(f"记录文件读取失败，已保留异常文件备份：{exc}")
        if warnings:
            messagebox.showwarning("数据读取提示", "\n".join(warnings))

    def item_status(self, item):
        # 恢复原始规则：仅"月度采购物品"且数量小于 2 才标记需补货；非月度采购物品不提醒。
        if item["quantity"] < 2 and item.get("category", "") == "月度采购物品":
            return "需补货"
        return "库存充足"

    def group_items(self):
        """按物品名称分组；同编码不同规格保留为独立明细。"""
        grouped_dict = {}
        for item in self.inventory:
            key = item["name"]
            group = grouped_dict.setdefault(key, {
                "key": key,
                "name": item["name"],
                "quantity": 0,
                "last_updated": "0000-00-00",
                "items": [],
            })
            group["quantity"] += item["quantity"]
            group["last_updated"] = max(group["last_updated"], item.get("last_updated", ""))
            group["items"].append(item)
        self.grouped_inventory = list(grouped_dict.values())
        self.grouped_inventory.sort(key=lambda x: (self.date_key(x.get("last_updated")), x["name"]), reverse=True)
        for group in self.grouped_inventory:
            group["status"] = "需补货" if any(self.item_status(i) == "需补货" for i in group["items"]) else "库存充足"
            group["spec_count"] = len({i.get("spec", "") for i in group["items"]})
            group["low_count"] = sum(1 for i in group["items"] if self.item_status(i) == "需补货")

    def get_selected_group(self):
        """返回主表格当前选中的物品分组；未选中或筛选后无匹配时返回 None。"""
        selection = self.tree.selection()
        if not selection:
            return None
        values = self.tree.item(selection[0], "values")
        if not values:
            return None
        name = str(values[0])
        return next((group for group in self.grouped_inventory if group["name"] == name), None)

    @staticmethod
    def item_display_text(item):
        """入库/出库下拉框中的物品明细文本。"""
        spec = item.get("spec", "")
        company = item.get("company", "") or "无公司"
        return f"{item['name']} ({spec}) [{company}] - 库存: {item['quantity']}"

    @staticmethod
    def company_filter_value(value):
        """把界面上的“无公司”选项还原成实际空公司值。"""
        return "" if value == "无公司" else value

    def get_quick_stock_item(self, mode):
        """根据表格选中项确定快速操作的明细。返回 (物品, 是否终止操作)。"""
        group = self.get_selected_group()
        if not group:
            return None, False

        candidates = list(group.get("items", []))
        if mode == "outbound":
            candidates = [item for item in candidates if self.safe_int(item.get("quantity")) > 0]
            if not candidates:
                messagebox.showinfo("提示", "所选物品当前库存为 0，无法出库。")
                return None, True

        if len(candidates) == 1:
            return candidates[0], False

        action = "入库" if mode == "restock" else "出库"
        chosen = self.show_stock_item_chooser(group.get("name", ""), candidates, action)
        return chosen, chosen is None

    def show_stock_item_chooser(self, name, items, action):
        """同名物品有多个规格/公司时，让用户再选一次具体明细。"""
        dialog = tk.Toplevel(self.root)
        dialog.title("选择物品明细")
        self.setup_dialog(dialog, 560, 380, resizable=False)
        dialog.configure(bg="#f0f2f5")
        dialog.grab_set()

        tk.Label(
            dialog,
            text="选择物品明细",
            font=self.title_font,
            bg="#4e73df",
            fg="white",
            padx=15,
            pady=10,
        ).pack(fill=tk.X)
        tk.Label(
            dialog,
            text=f"「{name}」有多个可用明细，请选择本次{action}的物品：",
            bg="#f0f2f5",
            font=self.label_font,
            anchor="w",
        ).pack(fill=tk.X, padx=15, pady=(12, 4))

        list_frame = tk.Frame(dialog, bg="#f0f2f5")
        list_frame.pack(fill=tk.BOTH, expand=True, padx=15, pady=8)

        columns = ("spec", "company", "quantity", "code")
        tree = ttk.Treeview(list_frame, columns=columns, show="headings", selectmode="browse")
        for col, text, width in (
            ("spec", "规格", 180),
            ("company", "公司", 140),
            ("quantity", "库存", 80),
            ("code", "编码", 110),
        ):
            tree.heading(col, text=text, anchor=tk.CENTER)
            tree.column(col, width=width, anchor=tk.CENTER)
        scrollbar = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=tree.yview)
        tree.configure(yscroll=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        row_map = {}
        for index, item in enumerate(items):
            iid = f"row{index}"
            tree.insert("", tk.END, iid=iid, values=(
                item.get("spec", ""),
                item.get("company", "") or "无公司",
                item.get("quantity", 0),
                item.get("code", ""),
            ))
            row_map[iid] = item
        children = tree.get_children()
        if children:
            tree.selection_set(children[0])
            tree.focus(children[0])

        result = {"item": None}

        def confirm():
            selection = tree.selection()
            if not selection:
                messagebox.showwarning("提示", "请先选择一条物品明细。", parent=dialog)
                return
            result["item"] = row_map[selection[0]]
            dialog.destroy()

        def cancel():
            dialog.destroy()

        button_frame = tk.Frame(dialog, bg="#f0f2f5")
        button_frame.pack(fill=tk.X, padx=15, pady=(0, 15))
        tk.Button(
            button_frame, text="取消", bg="#6c757d", fg="white",
            font=self.button_font, padx=15, pady=5, command=cancel,
        ).pack(side=tk.RIGHT, padx=5)
        tk.Button(
            button_frame, text=f"确认{action}", bg="#4e73df", fg="white",
            font=self.button_font, padx=15, pady=5, command=confirm,
        ).pack(side=tk.RIGHT, padx=5)

        tree.bind("<Double-1>", lambda event: confirm())
        dialog.bind("<Return>", lambda event: confirm())
        dialog.protocol("WM_DELETE_WINDOW", cancel)
        dialog.wait_window()
        return result["item"]

    @staticmethod
    def _atomic_write_bytes(path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".tmp_", dir=os.path.dirname(path))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    @staticmethod
    def _csv_bytes(rows, fields):
        class _Sink:
            def __init__(self):
                self.chunks = []

            def write(self, text):
                self.chunks.append(text)
                return len(text)

        import io
        buf = io.StringIO(newline="")
        writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
        return buf.getvalue().encode("utf-8-sig")

    def backup_data(self, full=False, label="auto"):
        """保存前自动备份 CSV；完整备份包含图片。"""
        os.makedirs(self.backup_dir, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        if full:
            path = os.path.join(self.backup_dir, f"喵数仓记_{label}_{stamp}.zip")
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
                for p in (self.inventory_path, self.records_path, self.settings_path):
                    if os.path.exists(p):
                        zf.write(p, os.path.basename(p))
                if os.path.isdir(self.images_dir):
                    for root, _, files in os.walk(self.images_dir):
                        for name in files:
                            p = os.path.join(root, name)
                            zf.write(p, os.path.relpath(p, self.data_dir))
            return path
        folder = os.path.join(self.backup_dir, f"{label}_{stamp}")
        os.makedirs(folder, exist_ok=False)
        for p in (self.inventory_path, self.records_path, self.settings_path):
            if os.path.exists(p):
                shutil.copy2(p, os.path.join(folder, os.path.basename(p)))
        return folder

    def save_data(self):
        """以临时文件 + 原子替换方式同时保存库存和记录。"""
        inv_bytes = self._csv_bytes(self.inventory, INVENTORY_FIELDS)
        rec_bytes = self._csv_bytes(self.records, RECORD_FIELDS)
        had_data = os.path.exists(self.inventory_path) or os.path.exists(self.records_path)
        if had_data:
            self.backup_data(full=False, label="auto")

        old_inv = open(self.inventory_path, "rb").read() if os.path.exists(self.inventory_path) else None
        old_rec = open(self.records_path, "rb").read() if os.path.exists(self.records_path) else None
        inv_tmp = self.inventory_path + ".tmp"
        rec_tmp = self.records_path + ".tmp"
        try:
            self._atomic_write_bytes(inv_tmp, inv_bytes)
            self._atomic_write_bytes(rec_tmp, rec_bytes)
            os.replace(inv_tmp, self.inventory_path)
            try:
                os.replace(rec_tmp, self.records_path)
            except Exception:
                if old_inv is None:
                    if os.path.exists(self.inventory_path):
                        os.remove(self.inventory_path)
                else:
                    self._atomic_write_bytes(self.inventory_path, old_inv)
                raise
        finally:
            for p in (inv_tmp, rec_tmp):
                if os.path.exists(p):
                    os.remove(p)

    def save_inventory(self):
        self.save_data()

    def save_records(self):
        self.save_data()

    def next_item_id(self):
        return max((self.safe_int(i.get("id")) for i in self.inventory), default=0) + 1

    def next_record_id(self):
        return max((self.safe_int(r.get("id")) for r in self.records), default=0) + 1

    def resolve_image_path(self, image_path):
        if not image_path:
            return ""
        if os.path.isabs(image_path):
            return image_path
        return os.path.join(self.data_dir, image_path)

    def store_image(self, source_path, item):
        """压缩并保存上传图片，返回相对路径。"""
        ext = os.path.splitext(source_path)[1].lower()
        if ext not in (".jpg", ".jpeg", ".png", ".bmp", ".webp"):
            raise ValueError("不支持的图片格式")
        month_dir = os.path.join(self.images_dir, datetime.now().strftime("%Y%m"))
        os.makedirs(month_dir, exist_ok=True)
        safe_label = re.sub(r'[\\/*?:"<>|]', "", f"{item.get('name', '物品')}_{item.get('spec', '')}")[:60]
        filename = f"{safe_label}_{datetime.now().strftime('%Y%m%d%H%M%S_%f')}.jpg"
        dest = os.path.join(month_dir, filename)
        with Image.open(source_path) as img:
            img = img.convert("RGB")
            img.thumbnail((1600, 1600), Image.LANCZOS)
            img.save(dest, "JPEG", quality=85, optimize=True)
        return os.path.relpath(dest, self.data_dir)

    def open_data_folder(self):
        try:
            os.startfile(self.data_dir)
        except Exception as exc:
            messagebox.showerror("错误", f"无法打开数据目录：{exc}")

    def create_full_backup(self):
        try:
            path = self.backup_data(full=True, label="完整备份")
            messagebox.showinfo("备份完成", f"完整备份已保存到：\n{path}")
        except Exception as exc:
            messagebox.showerror("备份失败", f"备份失败：{exc}")

    def restore_backup(self):
        path = filedialog.askopenfilename(
            title="选择喵数仓记备份文件",
            filetypes=[("喵数仓记备份", "*.zip")],
            initialdir=self.backup_dir if os.path.isdir(self.backup_dir) else self.data_dir,
        )
        if not path:
            return
        if not messagebox.askyesno("确认恢复", "恢复备份会覆盖当前库存和记录。程序会先自动备份当前数据。\n\n确定继续吗？"):
            return
        try:
            safety = self.backup_data(full=True, label="恢复前安全备份")
            with tempfile.TemporaryDirectory() as tmp:
                with zipfile.ZipFile(path, "r") as zf:
                    zf.extractall(tmp)
                inv = os.path.join(tmp, "inventory.csv")
                rec = os.path.join(tmp, "records.csv")
                if not os.path.exists(inv) or not os.path.exists(rec):
                    raise ValueError("备份中缺少 inventory.csv 或 records.csv")
                # 先验证文件可读，再覆盖当前数据。
                with open(inv, "r", newline="", encoding="utf-8-sig") as f:
                    list(csv.DictReader(f))
                with open(rec, "r", newline="", encoding="utf-8-sig") as f:
                    list(csv.DictReader(f))
                shutil.copy2(inv, self.inventory_path)
                shutil.copy2(rec, self.records_path)
                src_images = os.path.join(tmp, "record_images")
                if os.path.isdir(src_images):
                    shutil.copytree(src_images, self.images_dir, dirs_exist_ok=True)
            self.load_data()
            self.update_table()
            self.update_stats()
            messagebox.showinfo("恢复完成", f"数据已恢复。\n恢复前数据备份：{safety}")
        except Exception as exc:
            messagebox.showerror("恢复失败", f"恢复失败，当前数据未被替换：{exc}")

    def create_header(self):
        """创建页面头部"""
        header_frame = tk.Frame(self.root, bg="#4e73df", height=100)
        header_frame.pack(fill=tk.X, padx=10, pady=10)

        # 左侧logo和标题
        logo_frame = tk.Frame(header_frame, bg="#4e73df")
        logo_frame.pack(side=tk.LEFT, padx=20)

        self.logo_label = tk.Label(
            logo_frame,
            text="",
            font=("Arial", 28),
            bg="#4e73df",
            fg="white"
        )
        self.logo_label.pack(side=tk.LEFT, padx=(0, 10))

        title_frame = tk.Frame(logo_frame, bg="#4e73df")
        title_frame.pack(side=tk.LEFT)

        self.title_label = tk.Label(
            title_frame,
            text="喵数仓记",
            font=self.title_font,
            bg="#4e73df",
            fg="white"
        )
        self.title_label.pack(anchor="w")

        self.subtitle_label = tk.Label(
            title_frame,
            text=f"智能仓库库存管理系统  |  v{APP_VERSION}",
            font=self.subtitle_font,
            bg="#4e73df",
            fg="#e6e6ff"
        )
        self.subtitle_label.pack(anchor="w")

        # 右侧控制按钮
        controls_frame = tk.Frame(header_frame, bg="#4e73df")
        controls_frame.pack(side=tk.RIGHT, padx=20)

        self.add_btn = tk.Button(
            controls_frame,
            text="新增物品",
            bg="#1cc88a",
            fg="white",
            font=self.button_font,
            padx=15,
            pady=5,
            bd=0,
            command=self.open_add_dialog
        )
        self.add_btn.pack(side=tk.LEFT, padx=5)

        # 新增修改信息按钮
        self.edit_btn = tk.Button(
            controls_frame,
            text="修改信息",
            bg="#36b9cc",
            fg="white",
            font=self.button_font,
            padx=15,
            pady=5,
            bd=0,
            command=self.open_edit_dialog
        )
        self.edit_btn.pack(side=tk.LEFT, padx=5)

        # 新增入库按钮
        self.restock_btn = tk.Button(
            controls_frame,
            text="入库",
            bg="#4e73df",
            fg="white",
            font=self.button_font,
            padx=15,
            pady=5,
            bd=0,
            command=self.open_restock_dialog
        )
        self.restock_btn.pack(side=tk.LEFT, padx=5)

        # 将变更库存按钮改为出库按钮
        self.update_btn = tk.Button(
            controls_frame,
            text="出库",
            bg="#f6c23e",
            fg="white",
            font=self.button_font,
            padx=15,
            pady=5,
            bd=0,
            command=self.open_update_dialog
        )
        self.update_btn.pack(side=tk.LEFT, padx=5)

        self.history_btn = tk.Button(
            controls_frame,
            text="操作记录",
            bg="#e74a3b",
            fg="white",
            font=self.button_font,
            padx=15,
            pady=5,
            bd=0,
            command=self.open_history_dialog
        )
        self.history_btn.pack(side=tk.LEFT, padx=5)

        # 非模态更新横幅，发现新版时显示，不打断当前操作。
        self.update_banner = tk.Frame(self.root, bg="#fff3cd", height=42)
        self.update_message = tk.StringVar(value="")
        tk.Label(
            self.update_banner,
            textvariable=self.update_message,
            bg="#fff3cd",
            fg="#664d03",
            font=self.label_font,
            anchor="w",
        ).pack(side=tk.LEFT, padx=12, fill=tk.X, expand=True)
        tk.Button(
            self.update_banner, text="立即更新", bg="#f6c23e", fg="white",
            font=self.button_font, bd=0, padx=10, command=self.start_update,
        ).pack(side=tk.RIGHT, padx=4)
        tk.Button(
            self.update_banner, text="跳过此版本", bg="#6c757d", fg="white",
            font=self.button_font, bd=0, padx=10,
            command=lambda: self.skip_update(self.update_info),
        ).pack(side=tk.RIGHT, padx=4)
        tk.Button(
            self.update_banner, text="稍后再说", bg="#adb5bd", fg="white",
            font=self.button_font, bd=0, padx=10,
            command=lambda: self.update_banner.pack_forget(),
        ).pack(side=tk.RIGHT, padx=4)

    def create_stats(self):
        """创建统计信息卡片（圆角设计）"""
        stats_frame = tk.Frame(self.root, bg="#f0f2f5")
        self.stats_frame = stats_frame
        stats_frame.pack(fill=tk.X, padx=20, pady=(0, 20))

        # 库存物品总数（圆角卡片）
        stat1 = tk.Frame(stats_frame, bg="white", relief=tk.RAISED, bd=1)
        stat1.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 10), ipadx=15, ipady=10)

        # 使用Canvas创建圆角矩形
        canvas1 = tk.Canvas(stat1, width=60, height=60, bg="white", highlightthickness=0)
        canvas1.pack(side=tk.LEFT, padx=(10, 0))
        canvas1.create_oval(5, 5, 55, 55, fill="#4e73df", outline="#4e73df")
        canvas1.create_text(30, 30, text="📦", font=("Arial", 24), fill="white")

        text_frame1 = tk.Frame(stat1, bg="white")
        text_frame1.pack(side=tk.LEFT, padx=10, pady=10)

        # 计算唯一物品数量（按名称+规格）
        unique_items = set()
        for item in self.inventory:
            key = f"{item['name']}_{item['spec']}"
            unique_items.add(key)

        self.total_items = tk.Label(
            text_frame1,
            text=str(len(unique_items)),
            font=self.stat_font,
            bg="white",
            fg="#4e73df"
        )
        self.total_items.pack(anchor="w", padx=(20, 0))

        tk.Label(
            text_frame1,
            text="库存物品总数",
            font=self.stat_label_font,
            bg="white",
            fg="#6c757d"
        ).pack(anchor="w", padx=(20, 0))

        # 库存总量（圆角卡片）
        stat2 = tk.Frame(stats_frame, bg="white", relief=tk.RAISED, bd=1)
        stat2.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=10, ipadx=15, ipady=10)

        canvas2 = tk.Canvas(stat2, width=60, height=60, bg="white", highlightthickness=0)
        canvas2.pack(side=tk.LEFT, padx=(10, 0))
        canvas2.create_oval(5, 5, 55, 55, fill="#1cc88a", outline="#1cc88a")
        canvas2.create_text(30, 27, text="📊", font=("Arial", 24), fill="white")

        text_frame2 = tk.Frame(stat2, bg="white")
        text_frame2.pack(side=tk.LEFT, padx=10, pady=10)

        total_qty = sum(item["quantity"] for item in self.inventory)
        self.total_quantity = tk.Label(
            text_frame2,
            text=str(total_qty),
            font=self.stat_font,
            bg="white",
            fg="#1cc88a"
        )
        self.total_quantity.pack(anchor="w", padx=(20, 0))

        tk.Label(
            text_frame2,
            text="库存总量",
            font=self.stat_label_font,
            bg="white",
            fg="#6c757d"
        ).pack(anchor="w", padx=(20, 0))

        # 低库存物品（圆角卡片，点击可查看需补货清单）
        stat3 = tk.Frame(stats_frame, bg="white", relief=tk.RAISED, bd=1, cursor="hand2")
        stat3.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(10, 0), ipadx=15, ipady=10)

        canvas3 = tk.Canvas(stat3, width=60, height=60, bg="white", highlightthickness=0, cursor="hand2")
        canvas3.pack(side=tk.LEFT, padx=(10, 0))
        canvas3.create_oval(5, 5, 55, 55, fill="#f6c23e", outline="#f6c23e")
        canvas3.create_text(53, 30, text="⚠️", font=("Arial", 24), fill="white")

        text_frame3 = tk.Frame(stat3, bg="white", cursor="hand2")
        text_frame3.pack(side=tk.LEFT, padx=10, pady=10)

        low_stock = sum(1 for item in self.inventory if self.item_status(item) == "需补货")
        self.low_stock_items = tk.Label(
            text_frame3,
            text=str(low_stock),
            font=self.stat_font,
            bg="white",
            fg="#f6c23e",
            cursor="hand2"
        )
        self.low_stock_items.pack(anchor="w", padx=(20, 0))

        low_stock_label = tk.Label(
            text_frame3,
            text="低库存物品 · 点击查看",
            font=self.stat_label_font,
            bg="white",
            fg="#6c757d",
            cursor="hand2"
        )
        low_stock_label.pack(anchor="w", padx=(20, 0))

        # 点击卡片及内部任意控件都打开需补货清单
        for widget in (stat3, canvas3, text_frame3, self.low_stock_items, low_stock_label):
            widget.bind("<Button-1>", lambda e: self.open_low_stock_dialog())

    def create_inventory_table(self):
        """创建库存表格"""
        table_frame = tk.Frame(self.root, bg="#f0f2f5")
        table_frame.pack(fill=tk.BOTH, expand=True, padx=20, pady=(0, 20))

        # 表格标题
        header = tk.Frame(table_frame, bg="#4e73df")
        header.pack(fill=tk.X)

        tk.Label(
            header,
            text="库存物品清单",
            font=self.table_header_font,
            fg="white",
            bg="#4e73df",
            padx=15,
            pady=10
        ).pack(side=tk.LEFT)

        # 搜索框
        search_frame = tk.Frame(header, bg="#4e73df")
        search_frame.pack(side=tk.RIGHT, padx=15)

        self.search_var = tk.StringVar()
        search_entry = tk.Entry(
            search_frame,
            textvariable=self.search_var,
            font=self.entry_font,
            width=30
        )
        search_entry.pack(side=tk.LEFT, padx=(0, 5))
        search_entry.bind("<KeyRelease>", self.filter_table)

        tk.Button(
            search_frame,
            text="搜索",
            bg="#1cc88a",
            fg="white",
            font=self.button_font,
            padx=10,
            command=self.filter_table
        ).pack(side=tk.LEFT)

        # 表格
        table_container = tk.Frame(table_frame, bg="white", relief=tk.SUNKEN, bd=1)
        table_container.pack(fill=tk.BOTH, expand=True)

        # 创建带滚动条的表格容器
        table_wrapper = tk.Frame(table_container)
        table_wrapper.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        # 创建表格 - 只显示四列
        columns = ("name", "spec_count", "quantity", "last_updated", "status")
        self.tree = ttk.Treeview(
            table_wrapper,
            columns=columns,
            show="headings",
            selectmode="browse",
            style="Custom.Treeview"
        )

        # 自定义表格样式
        style = ttk.Style()
        style.configure("Custom.Treeview", font=self.table_font, rowheight=30)
        style.configure("Custom.Treeview.Heading", font=self.table_header_font)
        style.map("Custom.Treeview", background=[("selected", "#4e73df")])

        # 设置列标题（居中显示）
        self.tree.heading("name", text="物品名称", anchor=tk.CENTER)
        self.tree.heading("spec_count", text="规格数", anchor=tk.CENTER)
        self.tree.heading("quantity", text="当前库存", anchor=tk.CENTER)
        self.tree.heading("last_updated", text="最近操作日期", anchor=tk.CENTER)
        self.tree.heading("status", text="状态", anchor=tk.CENTER)

        # 设置列宽（居中显示）
        self.tree.column("name", width=300, anchor=tk.CENTER)
        self.tree.column("spec_count", width=90, anchor=tk.CENTER)
        self.tree.column("quantity", width=130, anchor=tk.CENTER)
        self.tree.column("last_updated", width=180, anchor=tk.CENTER)
        self.tree.column("status", width=130, anchor=tk.CENTER)

        # 添加滚动条
        scrollbar = ttk.Scrollbar(table_wrapper, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscroll=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.pack(fill=tk.BOTH, expand=True)

        # 绑定双击事件查看明细
        self.tree.bind("<Double-1>", self.show_item_details)

        # 填充数据
        self.update_table()

    def update_table(self):
        """更新表格数据"""
        # 重新分组数据
        self.group_items()

        # 清空表格
        for item in self.tree.get_children():
            self.tree.delete(item)

        # 添加分组后的数据
        for group in self.grouped_inventory:
            tags = ("red_font",) if group["status"] == "需补货" else ()
            self.tree.insert("", tk.END, values=(
                group["name"],
                group["spec_count"],
                group["quantity"],
                group["last_updated"],
                group["status"]
            ), tags=tags)

        # 配置红色字体标签
        self.tree.tag_configure("red_font", foreground="red")

    def filter_table(self, event=None):
        """根据搜索词过滤表格"""
        search_term = self.search_var.get().lower()

        # 清空表格
        for item in self.tree.get_children():
            self.tree.delete(item)

        # 搜索名称、编码、规格、公司、库位和购买链接。
        for group in self.grouped_inventory:
            haystack = [group["name"]]
            for item in group["items"]:
                haystack.extend([
                    item.get("code", ""), item.get("spec", ""), item.get("company", ""),
                    item.get("location", ""), item.get("purchase_link", ""),
                ])
            if search_term in " ".join(haystack).lower():
                tags = ("red_font",) if group["status"] == "需补货" else ()
                self.tree.insert("", tk.END, values=(
                    group["name"],
                    group["spec_count"],
                    group["quantity"],
                    group["last_updated"],
                    group["status"]
                ), tags=tags)

    def create_footer(self):
        """创建页脚和常用工具入口。"""
        footer_frame = tk.Frame(self.root, bg="#f0f2f5")
        footer_frame.pack(fill=tk.X, padx=10, pady=(0, 8))

        # 按钮先靠右放置，保证窗口变窄时按钮优先占位，不会被左侧长文本挤出可视区。
        for text, color, command in (
            ("检查更新", "#1cc88a", lambda: self.check_update(silent=False)),
            ("数据目录", "#6c757d", self.open_data_folder),
            ("备份/恢复", "#4e73df", self.open_backup_dialog),
            ("智能分析", "#36b9cc", self.open_smart_analysis),
        ):
            tk.Button(
                footer_frame, text=text, bg=color, fg="white",
                font=self.button_font, bd=0, padx=10, command=command,
            ).pack(side=tk.RIGHT, padx=3)

        # 左侧状态信息限制宽度并截断，避免长路径或长链接撑破布局、顶掉按钮。
        version_text = f"v{APP_VERSION}  |  数据目录：{self.data_dir}"
        if len(version_text) > 46:
            version_text = version_text[:43] + "..."
        tk.Label(
            footer_frame, text=version_text,
            font=self.label_font, fg="#6c757d", bg="#f0f2f5", anchor="w",
        ).pack(side=tk.LEFT)

        self.update_status_var = tk.StringVar(value="点击检查更新")
        tk.Label(
            footer_frame, textvariable=self.update_status_var,
            font=self.label_font, fg="#6c757d", bg="#f0f2f5",
            width=18, anchor="w",
        ).pack(side=tk.LEFT, padx=(12, 0))

    def setup_dialog(self, dialog, width, height, resizable=True):
        """居中对话框，并限制在屏幕可见范围内。"""
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        width = min(width, screen_w - 60)
        height = min(height, screen_h - 80)
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2)
        dialog.geometry(f"{width}x{height}+{x}+{y}")
        dialog.resizable(resizable, resizable)
        dialog.transient(self.root)

    def open_add_dialog(self):
        """打开新增物品对话框"""
        dialog = tk.Toplevel(self.root)
        dialog.title("新增物品")
        self.setup_dialog(dialog, 460, 820, resizable=True)

        # 设置对话框背景
        dialog.configure(bg="#f0f2f5")

        # 对话框标题
        tk.Label(
            dialog,
            text="新增物品",
            font=self.title_font,
            bg="#4e73df",
            fg="white",
            padx=15,
            pady=10
        ).pack(fill=tk.X)

        # 表单容器（增加滚动条）
        form_container = tk.Frame(dialog, bg="#f0f2f5")
        form_container.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        # 创建Canvas和滚动条
        canvas = tk.Canvas(form_container, bg="#f0f2f5", highlightthickness=0)
        scrollbar = ttk.Scrollbar(form_container, orient="vertical", command=canvas.yview)
        scrollable_frame = tk.Frame(canvas, bg="#f0f2f5")

        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(
                scrollregion=canvas.bbox("all")
            )
        )

        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)

        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        # 表单内容
        form_frame = tk.Frame(scrollable_frame, bg="#f0f2f5", padx=20, pady=20)
        form_frame.pack(fill=tk.BOTH, expand=True)

        # 物品编码
        tk.Label(form_frame, text="物品编码 *", bg="#f0f2f5", font=self.label_font).grid(row=0, column=0, sticky="w",
                                                                                         pady=(0, 5))
        code_var = tk.StringVar()
        code_entry = tk.Entry(form_frame, textvariable=code_var, font=self.entry_font, width=30)
        code_entry.grid(row=1, column=0, sticky="ew", pady=(0, 15))

        # 物品名称
        tk.Label(form_frame, text="物品名称 *", bg="#f0f2f5", font=self.label_font).grid(row=2, column=0, sticky="w",
                                                                                         pady=(0, 5))
        name_var = tk.StringVar()
        name_entry = tk.Entry(form_frame, textvariable=name_var, font=self.entry_font, width=30)
        name_entry.grid(row=3, column=0, sticky="ew", pady=(0, 15))

        # 物品规格
        tk.Label(form_frame, text="物品规格 *", bg="#f0f2f5", font=self.label_font).grid(row=4, column=0, sticky="w",
                                                                                         pady=(0, 5))
        spec_var = tk.StringVar()
        spec_entry = tk.Entry(form_frame, textvariable=spec_var, font=self.entry_font, width=30)
        spec_entry.grid(row=5, column=0, sticky="ew", pady=(0, 15))

        # 数量
        tk.Label(form_frame, text="数量 *", bg="#f0f2f5", font=self.label_font).grid(row=6, column=0, sticky="w",
                                                                                     pady=(0, 5))
        qty_var = tk.StringVar()
        qty_entry = tk.Entry(form_frame, textvariable=qty_var, font=self.entry_font, width=30)
        qty_entry.grid(row=7, column=0, sticky="ew", pady=(0, 15))

        # 申请公司
        tk.Label(form_frame, text="申请公司", bg="#f0f2f5", font=self.label_font).grid(row=8, column=0, sticky="w",
                                                                                       pady=(0, 5))
        company_var = tk.StringVar()
        company_entry = tk.Entry(form_frame, textvariable=company_var, font=self.entry_font, width=30)
        company_entry.grid(row=9, column=0, sticky="ew", pady=(0, 15))

        # 领取部门
        tk.Label(form_frame, text="领取部门", bg="#f0f2f5", font=self.label_font).grid(row=10, column=0, sticky="w",
                                                                                       pady=(0, 5))
        dept_var = tk.StringVar()
        dept_entry = tk.Entry(form_frame, textvariable=dept_var, font=self.entry_font, width=30)
        dept_entry.grid(row=11, column=0, sticky="ew", pady=(0, 15))

        # 领取人
        tk.Label(form_frame, text="领取人", bg="#f0f2f5", font=self.label_font).grid(row=12, column=0, sticky="w",
                                                                                     pady=(0, 5))
        recipient_var = tk.StringVar()
        recipient_entry = tk.Entry(form_frame, textvariable=recipient_var, font=self.entry_font, width=30)
        recipient_entry.grid(row=13, column=0, sticky="ew", pady=(0, 15))

        # 新增时间（物品入库时间）
        tk.Label(form_frame, text="新增时间（物品入库时间）*", bg="#f0f2f5", font=self.label_font).grid(row=14, column=0,
                                                                                                      sticky="w",
                                                                                                      pady=(0, 5))
        date_var = tk.StringVar(value=datetime.now().strftime("%Y-%m-%d"))
        date_entry = tk.Entry(form_frame, textvariable=date_var, font=self.entry_font, width=30)
        date_entry.grid(row=15, column=0, sticky="ew", pady=(0, 15))

        # 操作时间（系统自动记录）
        tk.Label(form_frame, text="操作时间（系统自动记录）", bg="#f0f2f5", font=self.label_font).grid(row=16, column=0,
                                                                                                     sticky="w",
                                                                                                     pady=(0, 5))
        operation_date_var = tk.StringVar(value=datetime.now().strftime("%Y-%m-%d"))
        operation_date_entry = tk.Entry(form_frame, textvariable=operation_date_var, font=self.entry_font, width=30,
                                        state="readonly")
        operation_date_entry.grid(row=17, column=0, sticky="ew", pady=(0, 15))

        # 在表单内容中添加类别选择（放在备注前面）
        tk.Label(form_frame, text="物品类别 *", bg="#f0f2f5", font=self.label_font).grid(row=18, column=0, sticky="w",
                                                                                         pady=(0, 5))
        category_var = tk.StringVar(value="非月度采购物品")
        category_frame = tk.Frame(form_frame, bg="#f0f2f5")
        category_frame.grid(row=19, column=0, sticky="w", pady=(0, 15))

        tk.Radiobutton(
            category_frame,
            text="非月度采购物品",
            variable=category_var,
            value="非月度采购物品",
            bg="#f0f2f5",
            font=self.label_font
        ).pack(side=tk.LEFT, padx=(0, 20))

        tk.Radiobutton(
            category_frame,
            text="月度采购物品",
            variable=category_var,
            value="月度采购物品",
            bg="#f0f2f5",
            font=self.label_font
        ).pack(side=tk.LEFT)

        # 调整备注的行号
        tk.Label(form_frame, text="备注", bg="#f0f2f5", font=self.label_font).grid(row=20, column=0, sticky="w",
                                                                                   pady=(0, 5))
        notes_var = tk.StringVar()
        notes_entry = tk.Entry(form_frame, textvariable=notes_var, font=self.entry_font, width=30)
        notes_entry.grid(row=21, column=0, sticky="ew", pady=(0, 20))

        # 在备注字段后面添加购买链接字段
        tk.Label(form_frame, text="购买链接", bg="#f0f2f5", font=self.label_font).grid(row=22, column=0, sticky="w",
                                                                                       pady=(0, 5))
        purchase_link_var = tk.StringVar()
        purchase_link_entry = tk.Entry(form_frame, textvariable=purchase_link_var, font=self.entry_font, width=30)
        purchase_link_entry.grid(row=23, column=0, sticky="ew", pady=(0, 20))

        # 库位字段（补货规则恢复为统一“数量小于 2”，不再单独设置阈值）
        tk.Label(form_frame, text="计量单位", bg="#f0f2f5", font=self.label_font).grid(row=24, column=0, sticky="w", pady=(0, 5))
        unit_var = tk.StringVar(value="件")
        unit_entry = tk.Entry(form_frame, textvariable=unit_var, font=self.entry_font, width=30)
        unit_entry.grid(row=25, column=0, sticky="ew", pady=(0, 15))

        tk.Label(form_frame, text="存放位置", bg="#f0f2f5", font=self.label_font).grid(row=26, column=0, sticky="w", pady=(0, 5))
        location_var = tk.StringVar()
        location_entry = tk.Entry(form_frame, textvariable=location_var, font=self.entry_font, width=30)
        location_entry.grid(row=27, column=0, sticky="ew", pady=(0, 20))

        # 按钮（确保在可见区域）
        btn_frame = tk.Frame(form_frame, bg="#f0f2f5")
        btn_frame.grid(row=28, column=0, sticky="e", pady=(10, 0))

        def submit():
            """提交新增表单"""
            code = code_var.get().strip()
            name = name_var.get().strip()
            spec = spec_var.get().strip()
            qty = qty_var.get().strip()
            company = company_var.get().strip()
            dept = dept_var.get().strip()
            recipient = recipient_var.get().strip()
            date = date_var.get().strip()
            operation_date = operation_date_var.get().strip()
            notes = notes_var.get().strip()
            purchase_link = purchase_link_var.get().strip()
            unit = unit_var.get().strip() or "件"
            location = location_var.get().strip()

            # 验证输入
            if not code or not name or not qty or not spec:
                messagebox.showerror("错误", "物品编码、名称、规格和数量是必填项！")
                return

            try:
                qty = int(qty)
                if qty <= 0:
                    raise ValueError
                datetime.strptime(date, "%Y-%m-%d")
                datetime.strptime(operation_date, "%Y-%m-%d")
            except ValueError:
                messagebox.showerror("错误", "数量必须为正整数，日期格式为 YYYY-MM-DD！")
                return

            # 同一编码可以对应多个规格；只有编码、名称、规格、公司都相同才合并。
            existing_item = next((item for item in self.inventory
                                  if item.get("code", "").lower().strip() == code.lower().strip()
                                  and item["name"].lower().strip() == name.lower().strip()
                                  and item.get("spec", "").lower().strip() == spec.lower().strip()
                                  and item.get("company", "").lower().strip() == company.lower().strip()), None)

            # 在创建新物品时添加category字段和purchase_link字段
            if existing_item:
                existing_item["quantity"] += qty
                existing_item["last_updated"] = date
                existing_item["category"] = category_var.get()
                if purchase_link:
                    existing_item["purchase_link"] = purchase_link
                existing_item["unit"] = unit
                existing_item["location"] = location
                item_id = existing_item["id"]
            else:
                # 创建新物品
                item_id = self.next_item_id()
                self.inventory.append({
                    "id": str(item_id),
                    "code": code,
                    "name": name,
                    "spec": spec,
                    "quantity": qty,
                    "company": company,
                    "last_updated": date,
                    "category": category_var.get(),
                    "purchase_link": purchase_link,
                    "unit": unit,
                    "location": location,
                })

            # 记录操作（添加到记录列表开头，确保最新记录在最上面）
            record_id = self.next_record_id()

            # 将新记录插入到列表开头（确保最新记录在最上面）
            new_record = {
                "id": str(record_id),
                "type": "add",
                "item_id": str(item_id),
                "code": code,
                "name": name,
                "spec": spec,
                "quantity": qty,
                "company": company,
                "department": dept,
                "recipient": recipient,
                "date": date,  # 物品新增时间
                "operation_date": operation_date,
                "notes": notes,
                "image_path": "",
            }
            self.records.insert(0, new_record)

            # 保存数据
            if not self.commit_data():
                submit_btn.config(state="normal") if "submit_btn" in locals() else None
                return

            # 更新UI
            self.update_table()
            self.update_stats()

            messagebox.showinfo("成功", "物品添加成功！")
            dialog.destroy()

        def cancel():
            """取消操作"""
            dialog.destroy()

        tk.Button(
            btn_frame,
            text="取消",
            bg="#6c757d",
            fg="white",
            font=self.button_font,
            padx=15,
            pady=5,
            command=cancel
        ).pack(side=tk.LEFT, padx=5)

        submit_btn = tk.Button(
            btn_frame,
            text="保存",
            bg="#4e73df",
            fg="white",
            font=self.button_font,
            padx=15,
            pady=5,
            command=submit
        )
        submit_btn.pack(side=tk.LEFT, padx=5)

        # 确保滚动到顶部
        canvas.yview_moveto(0)

    def open_edit_dialog(self):
        """打开修改物品名称对话框"""
        selected_item = self.tree.selection()
        if not selected_item:
            messagebox.showinfo("提示", "请先在表格中选择一个物品！")
            return

        # 获取选中的物品名称
        item_values = self.tree.item(selected_item)["values"]
        old_name = item_values[0]

        dialog = tk.Toplevel(self.root)
        dialog.title("修改物品名称")
        self.setup_dialog(dialog, 460, 260, resizable=False)

        # 设置对话框背景
        dialog.configure(bg="#f0f2f5")

        # 对话框标题
        tk.Label(
            dialog,
            text="修改物品名称",
            font=self.title_font,
            bg="#36b9cc",
            fg="white",
            padx=15,
            pady=10
        ).pack(fill=tk.X)

        # 表单容器
        form_frame = tk.Frame(dialog, bg="#f0f2f5", padx=20, pady=20)
        form_frame.pack(fill=tk.BOTH, expand=True)

        # 原物品名称
        tk.Label(form_frame, text="原物品名称", bg="#f0f2f5", font=self.label_font).grid(row=0, column=0, sticky="w")
        tk.Label(
            form_frame,
            text=old_name,
            bg="#f0f2f5",
            font=self.entry_font,
            padx=5,
            pady=5
        ).grid(row=0, column=1, sticky="w", padx=(10, 0))

        # 新物品名称
        tk.Label(form_frame, text="新物品名称 *", bg="#f0f2f5", font=self.label_font).grid(row=1, column=0, sticky="w",
                                                                                           pady=(10, 0))
        new_name_var = tk.StringVar()
        new_name_entry = tk.Entry(form_frame, textvariable=new_name_var, font=self.entry_font, width=30)
        new_name_entry.grid(row=1, column=1, sticky="ew", padx=(10, 0), pady=(10, 0))

        # 按钮
        btn_frame = tk.Frame(form_frame, bg="#f0f2f5")
        btn_frame.grid(row=2, column=0, columnspan=2, sticky="e", pady=(20, 0))

        def submit():
            """提交修改"""
            new_name = new_name_var.get().strip()
            if not new_name:
                messagebox.showerror("错误", "新物品名称不能为空！")
                return

            # 更新所有相关物品和历史记录中的名称，保持追溯一致。
            affected_ids = {item["id"] for item in self.inventory if item["name"] == old_name}
            for item in self.inventory:
                if item["name"] == old_name:
                    item["name"] = new_name
            for record in self.records:
                if record.get("item_id") in affected_ids or record.get("name") == old_name:
                    record["name"] = new_name
            self.records.insert(0, {
                "id": str(self.next_record_id()),
                "type": "update",
                "item_id": "",
                "code": "",
                "name": new_name,
                "spec": "",
                "quantity": 0,
                "company": "",
                "department": "",
                "recipient": "",
                "date": datetime.now().strftime("%Y-%m-%d"),
                "operation_date": datetime.now().strftime("%Y-%m-%d"),
                "notes": f"物品名称修改：{old_name} → {new_name}",
                "image_path": "",
            })

            # 保存数据
            if not self.commit_data():
                submit_btn.config(state="normal") if "submit_btn" in locals() else None
                return

            # 更新UI
            self.update_table()
            self.update_stats()

            messagebox.showinfo("成功", "物品名称修改成功！")
            dialog.destroy()

        def cancel():
            """取消操作"""
            dialog.destroy()

        tk.Button(
            btn_frame,
            text="取消",
            bg="#6c757d",
            fg="white",
            font=self.button_font,
            padx=15,
            pady=5,
            command=cancel
        ).pack(side=tk.LEFT, padx=5)

        submit_btn = tk.Button(
            btn_frame,
            text="保存",
            bg="#36b9cc",
            fg="white",
            font=self.button_font,
            padx=15,
            pady=5,
            command=submit
        )
        submit_btn.pack(side=tk.LEFT, padx=5)

    def open_restock_dialog(self):
        """打开入库对话框"""
        if not self.inventory:
            messagebox.showinfo("提示", "库存中没有物品，请先添加物品！")
            return

        # 主表格已选中物品时带入对应明细；多规格时先让用户选择一次。
        quick_item, stop = self.get_quick_stock_item("restock")
        if stop:
            return

        dialog = tk.Toplevel(self.root)
        dialog.title("物品入库")
        self.setup_dialog(dialog, 480, 700, resizable=True)

        # 设置对话框背景
        dialog.configure(bg="#f0f2f5")

        # 对话框标题
        tk.Label(
            dialog,
            text="物品入库",
            font=self.title_font,
            bg="#4e73df",
            fg="white",
            padx=15,
            pady=10
        ).pack(fill=tk.X)

        # 创建主框架
        main_frame = tk.Frame(dialog, bg="#f0f2f5")
        main_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        # 创建Canvas和滚动条
        canvas = tk.Canvas(main_frame, bg="#f0f2f5", highlightthickness=0)
        scrollbar = ttk.Scrollbar(main_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = tk.Frame(canvas, bg="#f0f2f5")

        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(
                scrollregion=canvas.bbox("all")
            )
        )

        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)

        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        # 表单内容
        form_frame = tk.Frame(scrollable_frame, bg="#f0f2f5", padx=20, pady=20)
        form_frame.pack(fill=tk.BOTH, expand=True)

        # 选择公司
        tk.Label(form_frame, text="选择公司 *", bg="#f0f2f5", font=self.label_font).grid(row=0, column=0, sticky="w",
                                                                                         pady=(0, 5))
        company_var = tk.StringVar()
        company_combobox = ttk.Combobox(
            form_frame,
            textvariable=company_var,
            font=self.entry_font,
            width=28,
            state="readonly"
        )

        # 获取所有公司名称（去重）；快速带入的物品没有公司时提供“无公司”选项。
        companies = sorted({item.get("company", "") for item in self.inventory if item.get("company")})
        if quick_item:
            quick_company = quick_item.get("company", "") or "无公司"
            if quick_company not in companies:
                companies.append(quick_company)
                companies.sort()
        company_combobox["values"] = companies
        if quick_item:
            company_var.set(quick_item.get("company", "") or "无公司")
        elif companies:
            company_combobox.current(0)
        company_combobox.grid(row=1, column=0, sticky="ew", pady=(0, 15))

        # 使用显示文本到物品 ID 的映射，避免名称或规格中包含分隔符时解析错误。
        item_map = {}
        id_to_display = {}

        def update_items_list(event=None):
            selected_company = self.company_filter_value(company_var.get())
            items = []
            item_map.clear()
            id_to_display.clear()

            for item in self.inventory:
                if selected_company and item.get("company", "") != selected_company:
                    continue
                display_text = self.item_display_text(item)
                while display_text in item_map:
                    display_text = f"{display_text} [ID:{item['id']}]"
                items.append(display_text)
                item_map[display_text] = item["id"]
                id_to_display[item["id"]] = display_text

            item_combobox["values"] = items
            preferred_display = id_to_display.get(quick_item["id"]) if quick_item else None
            if preferred_display:
                item_var.set(preferred_display)
            elif items:
                item_combobox.current(0)
            else:
                item_combobox.set("")
                item_var.set("")

        # 选择物品
        tk.Label(form_frame, text="选择物品 *", bg="#f0f2f5", font=self.label_font).grid(row=2, column=0, sticky="w",
                                                                                         pady=(0, 5))
        item_var = tk.StringVar()
        item_combobox = ttk.Combobox(
            form_frame,
            textvariable=item_var,
            font=self.entry_font,
            width=28,
            state="readonly"
        )
        item_combobox.grid(row=3, column=0, sticky="ew", pady=(0, 15))

        # 初始更新物品列表
        update_items_list()

        # 绑定公司选择变化事件
        company_var.trace_add("write", lambda *args: update_items_list())

        # 入库数量
        tk.Label(form_frame, text="入库数量 *", bg="#f0f2f5", font=self.label_font).grid(row=4, column=0, sticky="w",
                                                                                         pady=(0, 5))
        qty_var = tk.StringVar()
        qty_entry = tk.Entry(form_frame, textvariable=qty_var, font=self.entry_font, width=30)
        qty_entry.grid(row=5, column=0, sticky="ew", pady=(0, 15))
        tk.Label(
            form_frame,
            text="注意：入库操作会增加库存数量",
            bg="#f0f2f5",
            fg="#1cc88a",
            font=self.label_font
        ).grid(row=6, column=0, sticky="w", pady=(0, 10))

        # 入库时间
        tk.Label(form_frame, text="入库时间 *", bg="#f0f2f5", font=self.label_font).grid(row=7, column=0, sticky="w",
                                                                                         pady=(0, 5))
        date_var = tk.StringVar(value=datetime.now().strftime("%Y-%m-%d"))
        date_entry = tk.Entry(form_frame, textvariable=date_var, font=self.entry_font, width=30)
        date_entry.grid(row=8, column=0, sticky="ew", pady=(0, 15))

        # 操作时间
        tk.Label(form_frame, text="操作时间（系统自动记录）", bg="#f0f2f5", font=self.label_font).grid(row=9, column=0,
                                                                                                     sticky="w",
                                                                                                     pady=(0, 5))
        operation_date_var = tk.StringVar(value=datetime.now().strftime("%Y-%m-%d"))
        operation_date_entry = tk.Entry(form_frame, textvariable=operation_date_var, font=self.entry_font, width=30,
                                        state="readonly")
        operation_date_entry.grid(row=10, column=0, sticky="ew", pady=(0, 15))

        # 备注
        tk.Label(form_frame, text="备注", bg="#f0f2f5", font=self.label_font).grid(row=11, column=0, sticky="w",
                                                                                   pady=(0, 5))
        notes_var = tk.StringVar()
        notes_entry = tk.Entry(form_frame, textvariable=notes_var, font=self.entry_font, width=30)
        notes_entry.grid(row=12, column=0, sticky="ew", pady=(0, 15))

        # 按钮
        btn_frame = tk.Frame(form_frame, bg="#f0f2f5")
        btn_frame.grid(row=13, column=0, sticky="e", pady=(20, 0))

        def submit():
            """提交入库表单"""
            # 禁用提交按钮，防止重复提交
            submit_btn.config(state="disabled")

            selected_company = company_var.get()
            selected_item = item_var.get()
            qty = qty_var.get().strip()
            date = date_var.get().strip()
            operation_date = operation_date_var.get().strip()
            notes = notes_var.get().strip()

            # 验证输入
            if not selected_item or not qty:
                messagebox.showerror("错误", "请选择物品并输入数量！")
                submit_btn.config(state="normal")  # 重新启用按钮
                return

            try:
                qty = int(qty)
                if qty <= 0:
                    raise ValueError
                datetime.strptime(date, "%Y-%m-%d")
                datetime.strptime(operation_date, "%Y-%m-%d")
            except ValueError:
                messagebox.showerror("错误", "数量必须为正整数，日期格式为 YYYY-MM-DD！")
                submit_btn.config(state="normal")
                return

            item_id = item_map.get(selected_item)
            item = next((i for i in self.inventory if i["id"] == item_id), None)
            if not item:
                messagebox.showerror("错误", "未找到所选物品！")
                submit_btn.config(state="normal")  # 重新启用按钮
                return

            # 更新库存
            item["quantity"] += qty
            item["last_updated"] = date

            # 记录操作（添加到记录列表开头，确保最新记录在最上面）
            record_id = self.next_record_id()

            # 将新记录插入到列表开头（确保最新记录在最上面）
            new_record = {
                "id": str(record_id),
                "type": "restock",
                "item_id": item["id"],
                "code": item.get("code", ""),
                "name": item["name"],
                "spec": item.get("spec", ""),
                "quantity": qty,
                "company": item.get("company", ""),
                "department": "",  # 入库不需要部门
                "recipient": "",  # 入库不需要领取人
                "date": date,  # 物品入库时间
                "operation_date": operation_date,  # 操作时间
                "notes": notes,
                "image_path": ""  # 入库不需要图片
            }
            self.records.insert(0, new_record)

            # 保存数据
            if not self.commit_data():
                submit_btn.config(state="normal") if "submit_btn" in locals() else None
                return

            # 更新UI
            self.update_table()
            self.update_stats()

            messagebox.showinfo("成功", "物品入库成功！")
            dialog.destroy()

        def cancel():
            """取消操作"""
            dialog.destroy()

        tk.Button(
            btn_frame,
            text="取消",
            bg="#6c757d",
            fg="white",
            font=self.button_font,
            padx=15,
            pady=5,
            command=cancel
        ).pack(side=tk.LEFT, padx=5)

        submit_btn = tk.Button(
            btn_frame,
            text="确认入库",
            bg="#4e73df",
            fg="white",
            font=self.button_font,
            padx=15,
            pady=5,
            command=submit
        )
        submit_btn.pack(side=tk.LEFT, padx=5)

        # 确保滚动到顶部
        canvas.yview_moveto(0)
        # 更新滚动区域
        canvas.configure(scrollregion=canvas.bbox("all"))
        if quick_item:
            qty_entry.focus_set()

    def open_update_dialog(self):
        """打开出库对话框"""
        if not self.inventory:
            messagebox.showinfo("提示", "库存中没有物品，请先添加物品！")
            return

        # 主表格已选中物品时带入对应明细；多规格时先让用户选择一次。
        quick_item, stop = self.get_quick_stock_item("outbound")
        if stop:
            return

        dialog = tk.Toplevel(self.root)
        dialog.title("物品出库")
        self.setup_dialog(dialog, 480, 820, resizable=True)

        # 设置对话框背景
        dialog.configure(bg="#f0f2f5")

        # 对话框标题
        tk.Label(
            dialog,
            text="物品出库",
            font=self.title_font,
            bg="#f6c23e",
            fg="white",
            padx=15,
            pady=10
        ).pack(fill=tk.X)

        # 创建主框架
        main_frame = tk.Frame(dialog, bg="#f0f2f5")
        main_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        # 创建Canvas和滚动条
        canvas = tk.Canvas(main_frame, bg="#f0f2f5", highlightthickness=0)
        scrollbar = ttk.Scrollbar(main_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = tk.Frame(canvas, bg="#f0f2f5")

        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(
                scrollregion=canvas.bbox("all")
            )
        )

        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)

        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        # 表单内容
        form_frame = tk.Frame(scrollable_frame, bg="#f0f2f5", padx=20, pady=20)
        form_frame.pack(fill=tk.BOTH, expand=True)

        # 选择公司
        tk.Label(form_frame, text="选择公司 *", bg="#f0f2f5", font=self.label_font).grid(row=0, column=0, sticky="w",
                                                                                         pady=(0, 5))
        company_var = tk.StringVar()
        company_combobox = ttk.Combobox(
            form_frame,
            textvariable=company_var,
            font=self.entry_font,
            width=28,
            state="readonly"
        )

        # 获取所有公司名称（去重）；快速带入的物品没有公司时提供“无公司”选项。
        companies = sorted({item.get("company", "") for item in self.inventory if item.get("company")})
        if quick_item:
            quick_company = quick_item.get("company", "") or "无公司"
            if quick_company not in companies:
                companies.append(quick_company)
                companies.sort()
        company_combobox["values"] = companies
        if quick_item:
            company_var.set(quick_item.get("company", "") or "无公司")
        elif companies:
            company_combobox.current(0)
        company_combobox.grid(row=1, column=0, sticky="ew", pady=(0, 15))

        item_map = {}
        id_to_display = {}

        def update_items_list(event=None):
            selected_company = self.company_filter_value(company_var.get())
            items = []
            item_map.clear()
            id_to_display.clear()

            for item in self.inventory:
                if selected_company and item.get("company", "") != selected_company:
                    continue
                if self.safe_int(item.get("quantity")) > 0:
                    display_text = self.item_display_text(item)
                    while display_text in item_map:
                        display_text = f"{display_text} [ID:{item['id']}]"
                    items.append(display_text)
                    item_map[display_text] = item["id"]
                    id_to_display[item["id"]] = display_text

            item_combobox["values"] = items
            preferred_display = id_to_display.get(quick_item["id"]) if quick_item else None
            if preferred_display:
                item_var.set(preferred_display)
            elif items:
                item_combobox.current(0)
            else:
                item_combobox.set("")
                item_var.set("")

        # 选择物品
        tk.Label(form_frame, text="选择物品 *", bg="#f0f2f5", font=self.label_font).grid(row=2, column=0, sticky="w",
                                                                                         pady=(0, 5))
        item_var = tk.StringVar()
        item_combobox = ttk.Combobox(
            form_frame,
            textvariable=item_var,
            font=self.entry_font,
            width=28,
            state="readonly"
        )
        item_combobox.grid(row=3, column=0, sticky="ew", pady=(0, 15))

        # 初始更新物品列表
        update_items_list()

        # 绑定公司选择变化事件
        company_var.trace_add("write", lambda *args: update_items_list())

        # 领取数量
        tk.Label(form_frame, text="领取数量 *", bg="#f0f2f5", font=self.label_font).grid(row=4, column=0, sticky="w",
                                                                                         pady=(0, 5))
        qty_var = tk.StringVar()
        qty_entry = tk.Entry(form_frame, textvariable=qty_var, font=self.entry_font, width=30)
        qty_entry.grid(row=5, column=0, sticky="ew", pady=(0, 15))
        tk.Label(
            form_frame,
            text="注意：出库操作会减少库存数量",
            bg="#f0f2f5",
            fg="#e74a3b",
            font=self.label_font
        ).grid(row=6, column=0, sticky="w", pady=(0, 10))

        # 领取部门
        tk.Label(form_frame, text="领取部门 *", bg="#f0f2f5", font=self.label_font).grid(row=7, column=0, sticky="w",
                                                                                         pady=(0, 5))
        dept_var = tk.StringVar()
        dept_entry = tk.Entry(form_frame, textvariable=dept_var, font=self.entry_font, width=30)
        dept_entry.grid(row=8, column=0, sticky="ew", pady=(0, 15))

        # 领取人
        tk.Label(form_frame, text="领取人 *", bg="#f0f2f5", font=self.label_font).grid(row=9, column=0, sticky="w",
                                                                                       pady=(0, 5))
        recipient_var = tk.StringVar()
        recipient_entry = tk.Entry(form_frame, textvariable=recipient_var, font=self.entry_font, width=30)
        recipient_entry.grid(row=10, column=0, sticky="ew", pady=(0, 15))

        # 领取时间
        tk.Label(form_frame, text="领取时间（物品领取时间）*", bg="#f0f2f5", font=self.label_font).grid(row=11, column=0,
                                                                                                      sticky="w",
                                                                                                      pady=(0, 5))
        date_var = tk.StringVar(value=datetime.now().strftime("%Y-%m-%d"))
        date_entry = tk.Entry(form_frame, textvariable=date_var, font=self.entry_font, width=30)
        date_entry.grid(row=12, column=0, sticky="ew", pady=(0, 15))

        # 操作时间
        tk.Label(form_frame, text="操作时间（系统自动记录）", bg="#f0f2f5", font=self.label_font).grid(row=13, column=0,
                                                                                                     sticky="w",
                                                                                                     pady=(0, 5))
        operation_date_var = tk.StringVar(value=datetime.now().strftime("%Y-%m-%d"))
        operation_date_entry = tk.Entry(form_frame, textvariable=operation_date_var, font=self.entry_font, width=30,
                                        state="readonly")
        operation_date_entry.grid(row=14, column=0, sticky="ew", pady=(0, 15))

        # 备注
        tk.Label(form_frame, text="备注", bg="#f0f2f5", font=self.label_font).grid(row=15, column=0, sticky="w",
                                                                                   pady=(0, 5))
        notes_var = tk.StringVar()
        notes_entry = tk.Entry(form_frame, textvariable=notes_var, font=self.entry_font, width=30)
        notes_entry.grid(row=16, column=0, sticky="ew", pady=(0, 15))

        # 添加图片上传控件
        tk.Label(form_frame, text="上传图片 *", bg="#f0f2f5", font=self.label_font).grid(row=17, column=0, sticky="w",
                                                                                         pady=(0, 5))

        # 图片路径变量
        image_path_var = tk.StringVar()

        # 创建图片预览和路径显示的垂直布局框架
        image_container = tk.Frame(form_frame, bg="#f0f2f5")
        image_container.grid(row=18, column=0, sticky="ew", pady=(0, 10))

        # 图片预览标签
        image_label = tk.Label(image_container, bg="#f0f2f5")
        image_label.pack(side=tk.TOP, pady=(0, 5))

        # 图片路径显示
        image_path_display = tk.Label(
            image_container,
            textvariable=image_path_var,
            bg="#f0f2f5",
            font=self.label_font,
            wraplength=300
        )
        image_path_display.pack(side=tk.TOP, fill=tk.X)

        # 图片上传按钮
        def upload_image():
            file_path = filedialog.askopenfilename(
                title="选择图片",
                filetypes=[("图片文件", "*.jpg;*.jpeg;*.png;*.bmp")]
            )
            if file_path:
                try:
                    # 允许较大的原图，保存时自动压缩以节省空间。
                    if os.path.getsize(file_path) > 30 * 1024 * 1024:
                        messagebox.showerror("错误", "图片文件过大，请选择小于30MB的图片！")
                        return

                    # 验证图片格式
                    try:
                        img = Image.open(file_path)
                        img.verify()  # 验证图片完整性
                        img = Image.open(file_path)  # 重新打开已验证的图片
                    except Exception as e:
                        messagebox.showerror("错误", f"图片文件损坏或不支持: {str(e)}")
                        return

                    # 限制图片大小，防止过大
                    max_size = (300, 300)
                    img.thumbnail(max_size, Image.LANCZOS)
                    photo = ImageTk.PhotoImage(img)
                    image_label.configure(image=photo)
                    image_label.image = photo

                    # 显示文件名
                    image_path_var.set(os.path.basename(file_path))
                    # 保存完整路径
                    image_path_var.full_path = file_path

                    # 更新滚动区域
                    canvas.configure(scrollregion=canvas.bbox("all"))
                except Exception as e:
                    messagebox.showerror("错误", f"无法加载图片: {str(e)}")

        upload_btn = tk.Button(
            form_frame,
            text="浏览图片...",
            command=upload_image,
            bg="#4e73df",
            fg="white",
            font=self.button_font,
            padx=10
        )
        upload_btn.grid(row=19, column=0, sticky="w", pady=(0, 20))

        # 按钮框架
        btn_frame = tk.Frame(form_frame, bg="#f0f2f5")
        btn_frame.grid(row=20, column=0, sticky="e", pady=(10, 0))

        def submit():
            """提交变更表单"""
            # 禁用提交按钮，防止重复提交
            submit_btn.config(state="disabled")

            selected_company = company_var.get()
            selected_item = item_var.get()
            qty = qty_var.get().strip()
            dept = dept_var.get().strip()
            recipient = recipient_var.get().strip()
            date = date_var.get().strip()
            operation_date = operation_date_var.get().strip()
            notes = notes_var.get().strip()

            # 新增必填验证
            if not dept:
                messagebox.showerror("错误", "领取部门是必填项！")
                submit_btn.config(state="normal")  # 重新启用按钮
                return
            if not recipient:
                messagebox.showerror("错误", "领取人是必填项！")
                submit_btn.config(state="normal")  # 重新启用按钮
                return
            if not hasattr(image_path_var, 'full_path') or not image_path_var.full_path:
                messagebox.showerror("错误", "请上传领料单图片！")
                submit_btn.config(state="normal")  # 重新启用按钮
                return

            # 验证输入
            if not selected_item or not qty:
                messagebox.showerror("错误", "请选择物品并输入数量！")
                submit_btn.config(state="normal")  # 重新启用按钮
                return

            try:
                qty = int(qty)
                if qty <= 0:
                    raise ValueError
                datetime.strptime(date, "%Y-%m-%d")
                datetime.strptime(operation_date, "%Y-%m-%d")
            except ValueError:
                messagebox.showerror("错误", "数量必须为正整数，日期格式为 YYYY-MM-DD！")
                submit_btn.config(state="normal")
                return

            item_id = item_map.get(selected_item)
            item = next((i for i in self.inventory if i["id"] == item_id), None)
            if not item:
                messagebox.showerror("错误", "未找到所选物品！")
                submit_btn.config(state="normal")  # 重新启用按钮
                return

            # 检查库存是否足够
            if item["quantity"] < qty:
                messagebox.showerror("错误", f"库存不足！当前库存：{item['quantity']}")
                submit_btn.config(state="normal")  # 重新启用按钮
                return

            # 先保存图片，再修改库存；图片失败时不会影响库存。
            image_path = ""
            if hasattr(image_path_var, "full_path") and image_path_var.full_path:
                try:
                    image_path = self.store_image(image_path_var.full_path, item)
                except Exception as exc:
                    messagebox.showerror("图片保存失败", f"无法保存图片：{exc}")
                    submit_btn.config(state="normal")
                    return

            # 图片保存成功后才更新库存和记录。
            item["quantity"] -= qty
            item["last_updated"] = date
            record_id = self.next_record_id()
            new_record = {
                "id": str(record_id),
                "type": "outbound",
                "item_id": item["id"],
                "code": item.get("code", ""),
                "name": item["name"],
                "spec": item.get("spec", ""),
                "quantity": qty,
                "company": item.get("company", ""),
                "department": dept,
                "recipient": recipient,
                "date": date,
                "operation_date": operation_date,
                "notes": notes,
                "image_path": image_path,
            }
            self.records.insert(0, new_record)

            # 保存数据
            if not self.commit_data():
                submit_btn.config(state="normal") if "submit_btn" in locals() else None
                return

            # 更新UI
            self.update_table()
            self.update_stats()

            messagebox.showinfo("成功", "物品出库成功！")
            dialog.destroy()

        def cancel():
            """取消操作"""
            dialog.destroy()

        tk.Button(
            btn_frame,
            text="取消",
            bg="#6c757d",
            fg="white",
            font=self.button_font,
            padx=15,
            pady=5,
            command=cancel
        ).pack(side=tk.LEFT, padx=5)

        submit_btn = tk.Button(
            btn_frame,
            text="确认出库",
            bg="#f6c23e",
            fg="white",
            font=self.button_font,
            padx=15,
            pady=5,
            command=submit
        )
        submit_btn.pack(side=tk.LEFT, padx=5)

        # 确保滚动到顶部
        canvas.yview_moveto(0)
        # 更新滚动区域
        canvas.configure(scrollregion=canvas.bbox("all"))
        if quick_item:
            qty_entry.focus_set()

    def open_history_dialog(self):
        """打开操作记录对话框，支持关键词、公司和日期筛选。"""
        dialog = tk.Toplevel(self.root)
        dialog.title("操作记录")
        self.setup_dialog(dialog, 1200, 680, resizable=True)
        dialog.configure(bg="#f0f2f5")

        tk.Label(
            dialog, text="操作记录", font=self.title_font, bg="#36b9cc",
            fg="white", padx=15, pady=10,
        ).pack(fill=tk.X)

        filter_frame = tk.Frame(dialog, bg="#f0f2f5")
        filter_frame.pack(fill=tk.X, padx=10, pady=10)
        keyword_var = tk.StringVar()
        company_var = tk.StringVar(value="全部公司")
        start_var = tk.StringVar()
        end_var = tk.StringVar()

        tk.Label(filter_frame, text="关键词", bg="#f0f2f5", font=self.label_font).pack(side=tk.LEFT)
        tk.Entry(filter_frame, textvariable=keyword_var, width=24, font=self.entry_font).pack(side=tk.LEFT, padx=5)
        tk.Label(filter_frame, text="公司", bg="#f0f2f5", font=self.label_font).pack(side=tk.LEFT, padx=(8, 0))
        companies = sorted({r.get("company", "") for r in self.records if r.get("company")} |
                           {i.get("company", "") for i in self.inventory if i.get("company")})
        company_box = ttk.Combobox(filter_frame, textvariable=company_var, values=["全部公司"] + companies,
                                   width=16, state="readonly", font=self.entry_font)
        company_box.pack(side=tk.LEFT, padx=5)
        tk.Label(filter_frame, text="起始", bg="#f0f2f5", font=self.label_font).pack(side=tk.LEFT, padx=(8, 0))
        tk.Entry(filter_frame, textvariable=start_var, width=12, font=self.entry_font).pack(side=tk.LEFT, padx=5)
        tk.Label(filter_frame, text="结束", bg="#f0f2f5", font=self.label_font).pack(side=tk.LEFT)
        tk.Entry(filter_frame, textvariable=end_var, width=12, font=self.entry_font).pack(side=tk.LEFT, padx=5)

        tab_control = ttk.Notebook(dialog)
        tab_control.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))
        tabs = {}
        for key, title in (
            ("all", "全部记录"), ("add", "新增记录"), ("outbound", "出库记录"),
            ("restock", "入库记录"), ("change", "变更/删除记录"),
        ):
            tab = ttk.Frame(tab_control)
            tab_control.add(tab, text=title)
            tabs[key] = tab

        def filtered_records():
            keyword = keyword_var.get().strip().lower()
            company = company_var.get()
            start = start_var.get().strip()
            end = end_var.get().strip()
            result = []
            for record in self.records:
                if company != "全部公司" and record.get("company", "") != company:
                    continue
                op_date = record.get("operation_date", "")
                if start and op_date < start:
                    continue
                if end and op_date > end:
                    continue
                text = " ".join(str(record.get(k, "")) for k in
                                ("code", "name", "spec", "company", "department", "recipient", "notes")).lower()
                if keyword and keyword not in text:
                    continue
                result.append(record)
            return result

        def refresh(*_args):
            records = filtered_records()
            self.fill_records_table(tabs["all"], records, "物品时间")
            self.fill_records_table(tabs["add"], [r for r in records if r["type"] == "add"], "新增时间")
            self.fill_records_table(tabs["outbound"], [r for r in records if r["type"] == "outbound"], "领取时间")
            self.fill_records_table(tabs["restock"], [r for r in records if r["type"] == "restock"], "入库时间")
            self.fill_records_table(tabs["change"], [r for r in records if r["type"] in ("update", "delete")], "变更时间")

        tk.Button(filter_frame, text="筛选", bg="#1cc88a", fg="white", font=self.button_font,
                  bd=0, padx=10, command=refresh).pack(side=tk.LEFT, padx=8)
        tk.Button(filter_frame, text="重置", bg="#6c757d", fg="white", font=self.button_font,
                  bd=0, padx=10, command=lambda: (keyword_var.set(""), company_var.set("全部公司"),
                                                   start_var.set(""), end_var.set(""), refresh())).pack(side=tk.LEFT)
        keyword_var.trace_add("write", lambda *_: refresh())
        company_var.trace_add("write", lambda *_: refresh())
        start_var.trace_add("write", lambda *_: refresh())
        end_var.trace_add("write", lambda *_: refresh())
        refresh()

    def fill_records_table(self, parent, records, item_date_label):
        """填充记录表格。"""
        for child in parent.winfo_children():
            child.destroy()
        if not records:
            tk.Label(parent, text="没有操作记录", font=self.label_font, fg="#6c757d", pady=50).pack(fill=tk.BOTH, expand=True)
            return

        container = tk.Frame(parent)
        container.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)
        tree_frame = tk.Frame(container)
        tree_frame.pack(fill=tk.BOTH, expand=True)
        h_scrollbar = ttk.Scrollbar(tree_frame, orient="horizontal", command=lambda *args: None)
        h_scrollbar.pack(side="bottom", fill="x")
        v_scrollbar = ttk.Scrollbar(tree_frame, orient="vertical")
        v_scrollbar.pack(side="right", fill="y")

        columns = ("type", "operation_date", "item_date", "code", "name", "spec", "qty",
                   "company", "dept", "recipient", "notes", "image")
        tree = ttk.Treeview(tree_frame, columns=columns, show="headings",
                            xscrollcommand=h_scrollbar.set, yscrollcommand=v_scrollbar.set)
        tree.pack(fill=tk.BOTH, expand=True)
        h_scrollbar.config(command=tree.xview)
        v_scrollbar.config(command=tree.yview)

        headings = {
            "type": "操作类型", "operation_date": "操作时间", "item_date": item_date_label,
            "code": "物品编码", "name": "物品名称", "spec": "规格", "qty": "数量",
            "company": "公司", "dept": "领取部门", "recipient": "领取人",
            "notes": "备注", "image": "图片",
        }
        widths = {
            "type": 90, "operation_date": 115, "item_date": 115, "code": 110,
            "name": 160, "spec": 130, "qty": 60, "company": 120, "dept": 100,
            "recipient": 90, "notes": 180, "image": 70,
        }
        for col in columns:
            tree.heading(col, text=headings[col], anchor=tk.CENTER)
            tree.column(col, width=widths[col], anchor=tk.CENTER, minwidth=60)

        type_names = {"add": "新增", "restock": "入库", "outbound": "出库", "update": "变更", "delete": "删除"}
        for record in records:
            tree.insert("", tk.END, values=(
                type_names.get(record["type"], record["type"]),
                record.get("operation_date", ""), record.get("date", ""),
                record.get("code", "-"), record.get("name", ""), record.get("spec", "-"),
                record.get("quantity", 0), record.get("company", "-"),
                record.get("department", "-"), record.get("recipient", "-"),
                record.get("notes", "-"), "有" if record.get("image_path") else "无",
            ), tags=(record.get("image_path", ""),))

        def view_image(event):
            item = tree.identify_row(event.y)
            if item:
                tags = tree.item(item, "tags")
                if tags and tags[0]:
                    self.show_image(tags[0])

        tree.bind("<Double-1>", view_image)

    def show_image(self, image_path):
        """显示图片预览（添加关闭按钮和键盘事件）"""
        # 相对图片路径统一基于数据目录解析。
        image_path = self.resolve_image_path(image_path)

        if not os.path.exists(image_path):
            messagebox.showerror("错误", "图片文件不存在！")
            return

        image_dialog = tk.Toplevel(self.root)
        image_dialog.title("图片预览")
        self.setup_dialog(image_dialog, 560, 600, resizable=True)

        # # 设置窗口为模态（阻止操作记录窗口的操作）
        # image_dialog.grab_set()

        # 绑定窗口关闭事件
        def on_closing():
            image_dialog.grab_release()  # 释放模态
            image_dialog.destroy()

        image_dialog.protocol("WM_DELETE_WINDOW", on_closing)

        # 绑定ESC键关闭窗口
        def close_dialog(event=None):
            on_closing()

        image_dialog.bind("<Escape>", close_dialog)

        try:
            img = Image.open(image_path)
            # 调整图片大小以适应窗口
            max_size = (480, 480)
            img.thumbnail(max_size, Image.LANCZOS)
            photo = ImageTk.PhotoImage(img)

            # 创建图片容器
            img_container = tk.Frame(image_dialog)
            img_container.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

            img_label = tk.Label(img_container, image=photo)
            img_label.image = photo  # 保持引用
            img_label.pack(fill=tk.BOTH, expand=True)

            # 添加关闭按钮
            btn_frame = tk.Frame(image_dialog)
            btn_frame.pack(fill=tk.X, padx=10, pady=(0, 10))

            tk.Button(
                btn_frame,
                text="关闭 (ESC)",
                command=close_dialog,
                bg="#4e73df",
                fg="white",
                font=self.button_font,
                padx=10,
                pady=5
            ).pack(pady=5)

            # 添加图片路径信息
            tk.Label(
                btn_frame,
                text=f"图片路径: {image_path}",
                font=self.label_font,
                wraplength=480
            ).pack(pady=5)

            image_dialog.update_idletasks()

            def focus_preview():
                if image_dialog.winfo_exists():
                    image_dialog.lift()
                    image_dialog.focus_force()

            # 双击记录后立即把焦点交给图片预览窗口，不需要用户再手动点击。
            focus_preview()
            image_dialog.after(60, focus_preview)

        except Exception as e:
            messagebox.showerror("错误", f"无法加载图片: {str(e)}")
            image_dialog.destroy()

    def update_stats(self):
        """更新统计信息"""
        # 更新库存物品总数 - 统计唯一物品名称+规格的组合数量
        unique_items = set()
        for item in self.inventory:
            key = f"{item['name']}_{item['spec']}"  # 使用名称和规格组合作为唯一标识
            unique_items.add(key)
        self.total_items.config(text=str(len(unique_items)))

        # 更新库存总量
        total_qty = sum(item["quantity"] for item in self.inventory)
        self.total_quantity.config(text=str(total_qty))

        # 与原版一致：只统计"月度采购物品且数量小于 2"的明细。
        low_stock_items = [item for item in self.inventory if self.item_status(item) == "需补货"]
        self.low_stock_items.config(text=str(len(low_stock_items)))

    def open_low_stock_dialog(self):
        """打开需补货物品清单：仅显示状态为“需补货”的明细，支持按公司、关键词筛选。"""
        dialog = tk.Toplevel(self.root)
        dialog.title("需补货物品清单")
        self.setup_dialog(dialog, 1080, 620, resizable=True)
        dialog.configure(bg="#f0f2f5")

        tk.Label(
            dialog, text="需补货物品清单", font=self.title_font,
            bg="#f6c23e", fg="white", padx=15, pady=10,
        ).pack(fill=tk.X)

        # 筛选区：公司下拉 + 关键词搜索
        filter_frame = tk.Frame(dialog, bg="#f0f2f5")
        filter_frame.pack(fill=tk.X, padx=12, pady=(10, 4))

        tk.Label(filter_frame, text="公司：", font=self.label_font, bg="#f0f2f5").pack(side=tk.LEFT)
        companies = sorted({str(i.get("company", "")).strip() for i in self.inventory
                            if str(i.get("company", "")).strip()})
        company_values = ["全部公司"] + companies
        company_var = tk.StringVar(value="全部公司")
        company_combo = ttk.Combobox(
            filter_frame, textvariable=company_var, values=company_values,
            state="readonly", font=self.entry_font, width=18,
        )
        company_combo.pack(side=tk.LEFT, padx=(0, 14))

        tk.Label(filter_frame, text="搜索：", font=self.label_font, bg="#f0f2f5").pack(side=tk.LEFT)
        keyword_var = tk.StringVar()
        keyword_entry = tk.Entry(filter_frame, textvariable=keyword_var,
                                 font=self.entry_font, width=26)
        keyword_entry.pack(side=tk.LEFT, padx=(0, 6))

        tk.Button(
            filter_frame, text="清除筛选", bg="#6c757d", fg="white",
            font=self.button_font, bd=0, padx=10,
            command=lambda: (company_var.set("全部公司"), keyword_var.set(""), refresh()),
        ).pack(side=tk.LEFT)

        result_var = tk.StringVar(value="")
        tk.Label(filter_frame, textvariable=result_var, font=self.label_font,
                 bg="#f0f2f5", fg="#6c757d").pack(side=tk.RIGHT)

        # 表格
        columns = ("code", "name", "spec", "company", "quantity", "unit",
                   "location", "last_updated", "link")
        tree_frame = tk.Frame(dialog)
        tree_frame.pack(fill=tk.BOTH, expand=True, padx=12, pady=(4, 6))
        h_scroll = ttk.Scrollbar(tree_frame, orient="horizontal")
        h_scroll.pack(side="bottom", fill="x")
        v_scroll = ttk.Scrollbar(tree_frame, orient="vertical")
        v_scroll.pack(side="right", fill="y")
        tree = ttk.Treeview(tree_frame, columns=columns, show="headings",
                            xscrollcommand=h_scroll.set, yscrollcommand=v_scroll.set)
        tree.pack(fill=tk.BOTH, expand=True)
        h_scroll.config(command=tree.xview)
        v_scroll.config(command=tree.yview)

        headings = {
            "code": "物品编码", "name": "物品名称", "spec": "规格", "company": "申请公司",
            "quantity": "当前库存", "unit": "单位", "location": "库位",
            "last_updated": "最近操作日期", "link": "购买链接",
        }
        widths = {
            "code": 120, "name": 150, "spec": 130, "company": 120, "quantity": 90,
            "unit": 55, "location": 110, "last_updated": 120, "link": 180,
        }
        for col in columns:
            tree.heading(col, text=headings[col], anchor=tk.CENTER)
            tree.column(col, width=widths[col], anchor=tk.CENTER, minwidth=50)

        # 需补货明细集合（按当前规则：月度采购物品且数量小于 2）
        low_items = [i for i in self.inventory if self.item_status(i) == "需补货"]

        def refresh():
            for row in tree.get_children():
                tree.delete(row)
            company = company_var.get()
            keyword = keyword_var.get().strip().lower()
            shown = 0
            for item in low_items:
                if company != "全部公司" and str(item.get("company", "")).strip() != company:
                    continue
                if keyword:
                    haystack = " ".join(str(item.get(k, "")) for k in
                                        ("code", "name", "spec", "company", "location", "purchase_link"))
                    if keyword not in haystack.lower():
                        continue
                link = str(item.get("purchase_link", ""))
                display_link = link if len(link) <= 24 else link[:24] + "..."
                tree.insert("", tk.END, values=(
                    item.get("code", "-"), item.get("name", "-"), item.get("spec", "-"),
                    item.get("company", "-"), item["quantity"], item.get("unit", "件"),
                    item.get("location", "-"), item.get("last_updated", "-"), display_link,
                ), tags=(item["id"],))
                shown += 1
            total = len(low_items)
            result_var.set(f"显示 {shown} / {total} 条需补货物品")

        company_combo.bind("<<ComboboxSelected>>", lambda e: refresh())
        keyword_var.trace_add("write", lambda *a: refresh())

        btn_frame = tk.Frame(dialog, bg="#f0f2f5")
        btn_frame.pack(fill=tk.X, padx=12, pady=(0, 10))
        tk.Button(
            btn_frame, text="复制选中物品购买链接", bg="#1cc88a", fg="white",
            font=self.button_font, bd=0, padx=12, pady=5,
            command=lambda: self.copy_purchase_link(tree),
        ).pack(side=tk.LEFT, padx=5)
        tk.Button(
            btn_frame, text="关闭", bg="#6c757d", fg="white",
            font=self.button_font, bd=0, padx=12, pady=5,
            command=dialog.destroy,
        ).pack(side=tk.RIGHT, padx=5)

        tree.bind("<Double-1>", lambda e: self.copy_purchase_link(tree))
        refresh()

    def show_item_details(self, event):
        """显示物品明细"""
        selected_item = self.tree.selection()
        if not selected_item:
            return

        # 获取选中的物品名称
        item_values = self.tree.item(selected_item)["values"]
        item_name = item_values[0]

        # 查找分组数据
        group = next((g for g in self.grouped_inventory if g["name"] == item_name), None)
        if not group or not group["items"]:
            return

        # 打开明细对话框
        self.open_item_details_dialog(item_name, group["items"])

    def open_item_details_dialog(self, item_name, items):
        """打开物品明细对话框"""
        dialog = tk.Toplevel(self.root)
        dialog.title(f"物品明细: {item_name}")
        self.setup_dialog(dialog, 1080, 600, resizable=True)

        # 设置对话框背景
        dialog.configure(bg="#f0f2f5")

        # 对话框标题
        tk.Label(
            dialog,
            text=f"物品明细: {item_name}",
            font=self.title_font,
            bg="#4e73df",
            fg="white",
            padx=15,
            pady=10
        ).pack(fill=tk.X)

        # 创建表格 - 显示共享编码下的不同规格、单位与库位。
        columns = ("code", "spec", "company", "category", "quantity", "unit",
                   "location", "last_updated", "status", "purchase_link")
        tree_frame = tk.Frame(dialog)
        tree_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        h_scroll = ttk.Scrollbar(tree_frame, orient="horizontal")
        h_scroll.pack(side="bottom", fill="x")
        v_scroll = ttk.Scrollbar(tree_frame, orient="vertical")
        v_scroll.pack(side="right", fill="y")
        tree = ttk.Treeview(tree_frame, columns=columns, show="headings",
                            xscrollcommand=h_scroll.set, yscrollcommand=v_scroll.set)
        tree.pack(fill=tk.BOTH, expand=True)
        h_scroll.config(command=tree.xview)
        v_scroll.config(command=tree.yview)

        headings = {
            "code": "物品编码", "spec": "规格", "company": "申请公司", "category": "物品类别",
            "quantity": "库存数量", "unit": "单位", "location": "库位",
            "last_updated": "最近操作日期", "status": "状态", "purchase_link": "购买链接",
        }
        widths = {
            "code": 110, "spec": 140, "company": 120, "category": 130, "quantity": 80,
            "unit": 60, "location": 110, "last_updated": 120,
            "status": 80, "purchase_link": 180,
        }
        for col in columns:
            tree.heading(col, text=headings[col], anchor=tk.CENTER)
            tree.column(col, width=widths[col], anchor=tk.CENTER, minwidth=60)

        # 按钮框架 - 添加复制购买链接按钮
        btn_frame = tk.Frame(dialog, bg="#f0f2f5")
        btn_frame.pack(fill=tk.X, padx=10, pady=(0, 10))

        # 复制购买链接按钮
        copy_link_btn = tk.Button(
            btn_frame,
            text="复制选中物品购买链接",
            bg="#1cc88a",
            fg="white",
            font=self.button_font,
            padx=15,
            pady=5,
            command=lambda: self.copy_purchase_link(tree)
        )
        copy_link_btn.pack(side=tk.LEFT, padx=5)

        # 删除按钮
        delete_btn = tk.Button(
            btn_frame,
            text="删除选中物品",
            bg="#e74a3b",
            fg="white",
            font=self.button_font,
            padx=15,
            pady=5,
            command=lambda: self.delete_detail_item(tree, items, dialog)
        )
        delete_btn.pack(side=tk.LEFT, padx=5)

        # 关闭按钮
        close_btn = tk.Button(
            btn_frame,
            text="关闭",
            bg="#6c757d",
            fg="white",
            font=self.button_font,
            padx=15,
            pady=5,
            command=dialog.destroy
        )
        close_btn.pack(side=tk.RIGHT, padx=5)

        # 填充数据
        for item in items:
            status = self.item_status(item)
            purchase_link = item.get("purchase_link", "")
            display_link = purchase_link if len(purchase_link) <= 24 else purchase_link[:24] + "..."

            tree.insert("", tk.END, values=(
                item.get("code", "-"),
                item.get("spec", "-"),
                item.get("company", "-"),
                item.get("category", "-"),
                item["quantity"],
                item.get("unit", "件"),
                item.get("location", "-"),
                item.get("last_updated", "-"),
                status,
                display_link,
            ), tags=(item["id"],))

        # 绑定双击事件编辑明细
        tree.bind("<Double-1>", lambda e: self.edit_detail_item(tree, items))

    def copy_purchase_link(self, tree):
        """复制选中物品的购买链接"""
        selected_item = tree.selection()
        if not selected_item:
            messagebox.showwarning("警告", "请先选择一个物品！")
            return

        # 获取选中的物品ID
        tags = tree.item(selected_item, "tags")
        if not tags:
            return

        item_id = tags[0]

        # 根据物品ID在库存中查找购买链接
        purchase_link = ""
        for item in self.inventory:
            if item["id"] == item_id:
                purchase_link = item.get("purchase_link", "")
                break

        if not purchase_link:
            messagebox.showinfo("提示", "该物品没有购买链接！")
            return

        # 复制到剪贴板
        self.root.clipboard_clear()
        self.root.clipboard_append(purchase_link)
        self.root.update()  # 保持剪贴板内容
        messagebox.showinfo("成功", "购买链接已复制到剪贴板！")

    def delete_detail_item(self, tree, items, dialog):
        """删除选中的明细物品"""
        selected_item = tree.selection()
        if not selected_item:
            messagebox.showwarning("警告", "请先选择要删除的物品明细！")
            return

        # 获取选中的物品ID
        tags = tree.item(selected_item, "tags")
        if not tags:
            return

        item_id = tags[0]

        # 确认删除
        if not messagebox.askyesno("确认删除", "确定要删除这个物品明细吗？此操作不可恢复！"):
            return

        # 从库存中删除物品
        self.inventory = [item for item in self.inventory if item["id"] != item_id]

        # 添加删除记录
        record_id = self.next_record_id()

        # 查找被删除的物品信息
        deleted_item = next((item for item in items if item["id"] == item_id), None)
        if deleted_item:
            # 添加删除记录（插入到列表开头）
            delete_record = {
                "id": str(record_id),
                "type": "delete",
                "item_id": item_id,
                "code": deleted_item.get("code", ""),
                "name": deleted_item["name"],
                "spec": deleted_item.get("spec", ""),
                "quantity": 0,
                "company": deleted_item.get("company", ""),
                "department": "",
                "recipient": "",
                "date": datetime.now().strftime("%Y-%m-%d"),
                "operation_date": datetime.now().strftime("%Y-%m-%d"),
                "notes": "删除物品明细",
                "image_path": ""
            }
            self.records.insert(0, delete_record)

        # 保存数据
        if not self.commit_data():
            return

        # 更新UI
        self.update_table()
        self.update_stats()

        # 关闭对话框
        dialog.destroy()
        messagebox.showinfo("成功", "物品明细删除成功！")

    def edit_detail_item(self, tree, items):
        """编辑明细物品"""
        selected_item = tree.selection()
        if not selected_item:
            return

        # 获取选中的物品ID
        tags = tree.item(selected_item, "tags")
        if not tags:
            return

        item_id = tags[0]

        # 查找物品
        item = next((i for i in items if i["id"] == item_id), None)
        if not item:
            return

        # 打开编辑对话框
        self.open_edit_detail_dialog(item)

    def open_edit_detail_dialog(self, item):
        """打开编辑明细对话框"""
        dialog = tk.Toplevel(self.root)
        dialog.title("编辑物品明细")
        self.setup_dialog(dialog, 560, 680, resizable=True)

        # 设置对话框背景
        dialog.configure(bg="#f0f2f5")

        # 对话框标题
        tk.Label(
            dialog,
            text="编辑物品明细",
            font=self.title_font,
            bg="#36b9cc",
            fg="white",
            padx=15,
            pady=10
        ).pack(fill=tk.X)

        # 表单容器
        form_frame = tk.Frame(dialog, bg="#f0f2f5", padx=20, pady=20)
        form_frame.pack(fill=tk.BOTH, expand=True)

        # 物品名称（不可编辑）
        tk.Label(form_frame, text="物品名称", bg="#f0f2f5", font=self.label_font).grid(row=0, column=0, sticky="w")
        tk.Label(
            form_frame,
            text=item["name"],
            bg="#f0f2f5",
            font=self.entry_font,
            padx=5,
            pady=5
        ).grid(row=0, column=1, sticky="w", padx=(10, 0))

        # 规格
        tk.Label(form_frame, text="规格 *", bg="#f0f2f5", font=self.label_font).grid(row=1, column=0, sticky="w",
                                                                                     pady=(10, 0))
        spec_var = tk.StringVar(value=item.get("spec", ""))
        spec_entry = tk.Entry(form_frame, textvariable=spec_var, font=self.entry_font, width=30)
        spec_entry.grid(row=1, column=1, sticky="ew", padx=(10, 0), pady=(10, 0))

        # 在表单内容中添加类别选择（放在规格后面）
        tk.Label(form_frame, text="物品类别 *", bg="#f0f2f5", font=self.label_font).grid(row=2, column=0, sticky="w",
                                                                                         pady=(10, 0))
        category_var = tk.StringVar(value=item.get("category", "非月度采购物品"))
        category_frame = tk.Frame(form_frame, bg="#f0f2f5")
        category_frame.grid(row=2, column=1, sticky="w", pady=(10, 0))

        tk.Radiobutton(
            category_frame,
            text="非月度采购物品",
            variable=category_var,
            value="非月度采购物品",
            bg="#f0f2f5",
            font=self.label_font
        ).pack(side=tk.LEFT, padx=(0, 20))

        tk.Radiobutton(
            category_frame,
            text="月度采购物品",
            variable=category_var,
            value="月度采购物品",
            bg="#f0f2f5",
            font=self.label_font
        ).pack(side=tk.LEFT)

        # 调整后续组件的行号（公司、编码等）
        # 申请公司
        tk.Label(form_frame, text="申请公司", bg="#f0f2f5", font=self.label_font).grid(row=3, column=0, sticky="w",
                                                                                       pady=(10, 0))
        company_var = tk.StringVar(value=item.get("company", ""))
        company_entry = tk.Entry(form_frame, textvariable=company_var, font=self.entry_font, width=30)
        company_entry.grid(row=3, column=1, sticky="ew", padx=(10, 0), pady=(10, 0))

        # 物品编码
        tk.Label(form_frame, text="物品编码 *", bg="#f0f2f5", font=self.label_font).grid(row=4, column=0, sticky="w",
                                                                                         pady=(10, 0))
        code_var = tk.StringVar(value=item.get("code", ""))
        code_entry = tk.Entry(form_frame, textvariable=code_var, font=self.entry_font, width=30)
        code_entry.grid(row=4, column=1, sticky="ew", padx=(10, 0), pady=(10, 0))

        # 在物品编码后面添加购买链接字段
        tk.Label(form_frame, text="购买链接", bg="#f0f2f5", font=self.label_font).grid(row=5, column=0, sticky="w",
                                                                                       pady=(10, 0))
        purchase_link_var = tk.StringVar(value=item.get("purchase_link", ""))
        purchase_link_entry = tk.Entry(form_frame, textvariable=purchase_link_var, font=self.entry_font, width=30)
        purchase_link_entry.grid(row=5, column=1, sticky="ew", padx=(10, 0), pady=(10, 0))

        tk.Label(form_frame, text="计量单位", bg="#f0f2f5", font=self.label_font).grid(row=6, column=0, sticky="w", pady=(10, 0))
        unit_var = tk.StringVar(value=item.get("unit", "件"))
        tk.Entry(form_frame, textvariable=unit_var, font=self.entry_font, width=30).grid(
            row=6, column=1, sticky="ew", padx=(10, 0), pady=(10, 0))

        tk.Label(form_frame, text="存放位置", bg="#f0f2f5", font=self.label_font).grid(row=7, column=0, sticky="w", pady=(10, 0))
        location_var = tk.StringVar(value=item.get("location", ""))
        tk.Entry(form_frame, textvariable=location_var, font=self.entry_font, width=30).grid(
            row=7, column=1, sticky="ew", padx=(10, 0), pady=(10, 0))

        # 按钮
        btn_frame = tk.Frame(form_frame, bg="#f0f2f5")
        btn_frame.grid(row=8, column=0, columnspan=2, sticky="e", pady=(20, 0))

        def submit():
            """提交修改"""
            # 验证输入；编码允许重复，不做唯一性限制。
            if not spec_var.get().strip():
                messagebox.showerror("错误", "规格不能为空！")
                return
            if not code_var.get().strip():
                messagebox.showerror("错误", "物品编码不能为空！")
                return
            old_code = item.get("code", "")
            new_code = code_var.get().strip()
            item["spec"] = spec_var.get().strip()
            item["company"] = company_var.get().strip()
            item["code"] = new_code
            item["category"] = category_var.get()
            item["purchase_link"] = purchase_link_var.get().strip()
            item["unit"] = unit_var.get().strip() or "件"
            item["location"] = location_var.get().strip()

            # 更新相关的操作记录
            for record in self.records:
                if record.get("code", "") == old_code and record.get("item_id", "") == item["id"]:
                    record["code"] = new_code

            # 记录操作
            record_id = self.next_record_id()

            # 将新记录插入到列表开头（确保最新记录在最上面）
            new_record = {
                "id": str(record_id),
                "type": "update",
                "item_id": item["id"],
                "code": new_code,
                "name": item["name"],
                "spec": item.get("spec", ""),
                "quantity": 0,  # 编辑操作不改变数量
                "company": item.get("company", ""),
                "department": "",  # 编辑操作不涉及部门
                "recipient": "",  # 编辑操作不涉及领取人
                "date": datetime.now().strftime("%Y-%m-%d"),  # 物品编辑时间
                "operation_date": datetime.now().strftime("%Y-%m-%d"),  # 操作时间
                "notes": "编辑物品明细",
                "image_path": ""  # 编辑操作不涉及图片
            }
            self.records.insert(0, new_record)

            # 保存数据
            if not self.commit_data():
                submit_btn.config(state="normal") if "submit_btn" in locals() else None
                return

            # 更新UI
            self.update_table()
            self.update_stats()

            messagebox.showinfo("成功", "物品明细修改成功！")
            dialog.destroy()

        def cancel():
            """取消操作"""
            dialog.destroy()

        tk.Button(
            btn_frame,
            text="取消",
            bg="#6c757d",
            fg="white",
            font=self.button_font,
            padx=15,
            pady=5,
            command=cancel
        ).pack(side=tk.LEFT, padx=5)

        submit_btn = tk.Button(
            btn_frame,
            text="保存",
            bg="#36b9cc",
            fg="white",
            font=self.button_font,
            padx=15,
            pady=5,
            command=submit
        )
        submit_btn.pack(side=tk.LEFT, padx=5)


    def commit_data(self):
        """保存失败时回滚到磁盘数据，避免界面与文件不一致。"""
        try:
            self.save_data()
            return True
        except Exception as exc:
            try:
                self.load_data()
                if hasattr(self, "tree"):
                    self.update_table()
                    self.update_stats()
            except Exception:
                pass
            messagebox.showerror("保存失败", f"数据保存失败，已恢复为上次保存状态：\n{exc}")
            return False

    @staticmethod
    def record_is_outbound(record):
        if record.get("type") == "outbound":
            return True
        # 旧版把出库和编辑都记为 update，通过领料信息识别旧出库记录。
        return (record.get("type") == "update" and record.get("quantity", 0) > 0 and
                bool(record.get("department") or record.get("recipient") or record.get("image_path")))

    def open_smart_analysis(self):
        """打开补货建议、月度趋势和异常提醒。"""
        dialog = tk.Toplevel(self.root)
        dialog.title("智能库存分析")
        self.setup_dialog(dialog, 1120, 720, resizable=True)
        dialog.configure(bg="#f0f2f5")
        tk.Label(dialog, text="智能库存分析", font=self.title_font, bg="#36b9cc",
                 fg="white", padx=15, pady=10).pack(fill=tk.X)
        notebook = ttk.Notebook(dialog)
        notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        # 补货建议
        tab = ttk.Frame(notebook)
        notebook.add(tab, text="补货建议")
        info = tk.Label(tab, text="按近 90 天出库速度估算；月度采购物品数量小于 2 才标记需补货，建议采购量结合近 30 天消耗。",
                        font=self.label_font, fg="#6c757d")
        info.pack(anchor="w", padx=8, pady=8)
        columns = ("name", "spec", "company", "stock", "unit", "out90", "daily",
                   "days_left", "suggest", "link")
        frame = tk.Frame(tab)
        frame.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))
        vscroll = ttk.Scrollbar(frame, orient="vertical")
        vscroll.pack(side="right", fill="y")
        hscroll = ttk.Scrollbar(frame, orient="horizontal")
        hscroll.pack(side="bottom", fill="x")
        tree = ttk.Treeview(frame, columns=columns, show="headings",
                            yscrollcommand=vscroll.set, xscrollcommand=hscroll.set)
        tree.pack(fill=tk.BOTH, expand=True)
        vscroll.config(command=tree.yview)
        hscroll.config(command=tree.xview)
        headings = {
            "name": "物品名称", "spec": "规格", "company": "公司", "stock": "当前库存",
            "unit": "单位", "out90": "近90天出库", "daily": "日均消耗",
            "days_left": "预计可用天数", "suggest": "建议采购", "link": "购买链接",
        }
        widths = {"name": 150, "spec": 130, "company": 110, "stock": 80,
                  "unit": 55, "out90": 90, "daily": 80, "days_left": 100, "suggest": 90, "link": 160}
        for col in columns:
            tree.heading(col, text=headings[col], anchor=tk.CENTER)
            tree.column(col, width=widths[col], anchor=tk.CENTER, minwidth=55)

        cutoff = datetime.now() - timedelta(days=90)
        outbound_by_item = {}
        for record in self.records:
            if not self.record_is_outbound(record):
                continue
            op_date = self.date_key(record.get("operation_date"))
            if op_date < cutoff:
                continue
            key = record.get("item_id") or f"{record.get('code')}|{record.get('name')}|{record.get('spec')}"
            outbound_by_item[key] = outbound_by_item.get(key, 0) + max(0, record.get("quantity", 0))

        suggestions = []
        for item in self.inventory:
            key = item["id"] or f"{item.get('code')}|{item.get('name')}|{item.get('spec')}"
            out90 = outbound_by_item.get(key, 0)
            daily = out90 / 90.0
            days_left = item["quantity"] / daily if daily > 0 else None
            target = max(2, int(daily * 30 + 0.999))
            suggest = max(0, target - item["quantity"])
            if suggest > 0 or self.item_status(item) == "需补货" or (days_left is not None and days_left < 30):
                suggestions.append((item, out90, daily, days_left, suggest))
        suggestions.sort(key=lambda x: (x[4], x[3] if x[3] is not None else 99999), reverse=True)
        for item, out90, daily, days_left, suggest in suggestions:
            tree.insert("", tk.END, values=(
                item["name"], item.get("spec", ""), item.get("company", ""), item["quantity"],
                item.get("unit", "件"), out90, f"{daily:.2f}",
                "—" if days_left is None else f"{days_left:.1f}", suggest,
                "复制链接" if item.get("purchase_link") else "无",
            ), tags=(item["id"],))
        if not suggestions:
            tree.insert("", tk.END, values=("暂无补货建议", "", "", "", "", "", "", "", "", ""))

        def copy_link(event=None):
            selected = tree.selection()
            if not selected:
                return
            item_id = tree.item(selected[0], "tags")[0]
            item = next((i for i in self.inventory if i["id"] == item_id), None)
            if item and item.get("purchase_link"):
                self.root.clipboard_clear()
                self.root.clipboard_append(item["purchase_link"])
                self.root.update()
                messagebox.showinfo("已复制", "购买链接已复制到剪贴板")
        tree.bind("<Double-1>", copy_link)

        # 月度趋势
        trend_tab = ttk.Frame(notebook)
        notebook.add(trend_tab, text="近6个月趋势")
        trend_cols = ("month", "add", "restock", "outbound", "net")
        trend_tree = ttk.Treeview(trend_tab, columns=trend_cols, show="headings")
        trend_tree.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        for col, text, width in (("month", "月份", 140), ("add", "新增", 100), ("restock", "入库", 100),
                                 ("outbound", "出库", 100), ("net", "净变化", 100)):
            trend_tree.heading(col, text=text, anchor=tk.CENTER)
            trend_tree.column(col, width=width, anchor=tk.CENTER)
        months = []
        for offset in range(5, -1, -1):
            d = datetime.now().replace(day=1) - timedelta(days=1)
            for _ in range(offset):
                d = d.replace(day=1) - timedelta(days=1)
            months.append(d.strftime("%Y-%m"))
        for month in months:
            add_qty = sum(r.get("quantity", 0) for r in self.records if r.get("type") == "add" and r.get("operation_date", "").startswith(month))
            restock_qty = sum(r.get("quantity", 0) for r in self.records if r.get("type") == "restock" and r.get("operation_date", "").startswith(month))
            out_qty = sum(r.get("quantity", 0) for r in self.records if self.record_is_outbound(r) and r.get("operation_date", "").startswith(month))
            trend_tree.insert("", tk.END, values=(month, add_qty, restock_qty, out_qty, add_qty + restock_qty - out_qty))

        # 异常提醒
        anomaly_tab = ttk.Frame(notebook)
        notebook.add(anomaly_tab, text="异常提醒")
        anomalies = []
        for record in self.records:
            if record.get("image_path") and not os.path.exists(self.resolve_image_path(record["image_path"])):
                anomalies.append(("图片缺失", f"{record.get('name', '')} {record.get('spec', '')} / {record['image_path']}"))
        for item in self.inventory:
            if item["quantity"] == 0:
                anomalies.append(("零库存", f"{item['name']} / {item.get('spec', '')} / {item.get('company', '')}"))
            if self.date_key(item.get("last_updated")) < datetime.now() - timedelta(days=180):
                anomalies.append(("长期未变动", f"{item['name']} / {item.get('spec', '')} / 最近操作 {item.get('last_updated', '')}"))
        if not anomalies:
            anomalies.append(("正常", "未发现明显异常"))
        anomaly_tree = ttk.Treeview(anomaly_tab, columns=("type", "detail"), show="headings")
        anomaly_tree.heading("type", text="类型", anchor=tk.CENTER)
        anomaly_tree.heading("detail", text="详情", anchor=tk.W)
        anomaly_tree.column("type", width=140, anchor=tk.CENTER)
        anomaly_tree.column("detail", width=850, anchor=tk.W)
        anomaly_tree.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        for kind, detail in anomalies:
            anomaly_tree.insert("", tk.END, values=(kind, detail))

    def open_backup_dialog(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("备份与恢复")
        self.setup_dialog(dialog, 560, 300, resizable=False)
        dialog.configure(bg="#f0f2f5")
        tk.Label(dialog, text="备份与恢复", font=self.title_font, bg="#4e73df",
                 fg="white", padx=15, pady=10).pack(fill=tk.X)
        body = tk.Frame(dialog, bg="#f0f2f5", padx=20, pady=20)
        body.pack(fill=tk.BOTH, expand=True)
        tk.Label(body, text="每次保存前会自动备份 CSV；完整备份包含库存、记录和图片。",
                 font=self.label_font, bg="#f0f2f5", wraplength=500, justify="left").pack(anchor="w", pady=5)
        tk.Label(body, text=f"备份目录：{self.backup_dir}", font=self.label_font,
                 bg="#f0f2f5", fg="#6c757d", wraplength=500, justify="left").pack(anchor="w", pady=5)
        buttons = tk.Frame(body, bg="#f0f2f5")
        buttons.pack(fill=tk.X, pady=20)
        tk.Button(buttons, text="立即完整备份", bg="#1cc88a", fg="white", font=self.button_font,
                  bd=0, padx=12, pady=6, command=self.create_full_backup).pack(side=tk.LEFT, padx=4)
        tk.Button(buttons, text="恢复备份", bg="#f6c23e", fg="white", font=self.button_font,
                  bd=0, padx=12, pady=6, command=self.restore_backup).pack(side=tk.LEFT, padx=4)
        tk.Button(buttons, text="打开备份目录", bg="#6c757d", fg="white", font=self.button_font,
                  bd=0, padx=12, pady=6, command=lambda: os.startfile(self.backup_dir)).pack(side=tk.LEFT, padx=4)

    @staticmethod
    def version_tuple(version):
        parts = re.findall(r"\d+", str(version))[:3]
        return tuple(int(p) for p in parts) + (0,) * (3 - len(parts))

    def _fetch_manifest(self, url):
        # API 地址使用固定 ref 参数；只有 GitHub 原始文件地址需要破 CDN 缓存。
        if urlparse(url).netloc == "api.github.com":
            cache_url = url
        else:
            cache_url = url + ("&" if "?" in url else "?") + f"_t={int(time.time())}"
        req = Request(cache_url, headers={"User-Agent": f"MiaoShuCangJi/{APP_VERSION}"})
        with urlopen(req, timeout=6) as resp:
            data = resp.read(256 * 1024)
        if not data.lstrip().startswith(b"{"):
            raise ValueError("更新清单格式不正确")
        info = json.loads(data.decode("utf-8"))
        # GitHub 内容接口返回 Base64，解码后再读取真正的更新清单。
        if info.get("encoding") == "base64" and "content" in info:
            info = json.loads(base64.b64decode(info["content"]).decode("utf-8"))
        for key in ("version", "download_url", "sha256", "size"):
            if key not in info:
                raise ValueError(f"更新清单缺少 {key}")
        return info

    def check_update(self, silent=False):
        if getattr(self, "_checking_update", False):
            return
        self._checking_update = True
        if hasattr(self, "update_status_var"):
            self.update_status_var.set("正在检查更新…")

        def worker():
            results = []
            errors = []
            not_configured = 0
            with ThreadPoolExecutor(max_workers=len(UPDATE_MANIFEST_URLS)) as pool:
                futures = {pool.submit(self._fetch_manifest, url): url for url in UPDATE_MANIFEST_URLS}
                for future in as_completed(futures):
                    url = futures[future]
                    try:
                        results.append((future.result(), url))
                    except HTTPError as exc:
                        if exc.code == 404:
                            not_configured += 1
                        else:
                            errors.append(f"HTTP {exc.code}")
                    except Exception as exc:
                        errors.append(str(exc))
            if not results:
                if not_configured == len(UPDATE_MANIFEST_URLS):
                    self.root.after(0, lambda: self._finish_update_check(
                        False, None, "", "线上更新清单尚未上传", silent, "not_configured"))
                else:
                    self.root.after(0, lambda: self._finish_update_check(
                        False, None, "", "检查更新失败，请稍后重试", silent, "network"))
                return
            results.sort(key=lambda x: self.version_tuple(x[0].get("version")), reverse=True)
            info, source = results[0]
            has_new = self.version_tuple(info["version"]) > self.version_tuple(APP_VERSION)
            self.root.after(0, lambda: self._finish_update_check(has_new, info, source, "", silent, ""))

        threading.Thread(target=worker, daemon=True).start()

    def _finish_update_check(self, has_new, info, source, error, silent, error_kind=""):
        self._checking_update = False
        if error:
            if error_kind == "not_configured":
                self.update_status_var.set("在线更新暂未配置")
                if not silent:
                    messagebox.showinfo(
                        "检查更新",
                        "线上更新清单尚未上传，当前软件可以正常使用。\n\n"
                        "上传 version.json 后，点击“检查更新”即可获取新版本。"
                    )
            else:
                self.update_status_var.set("检查更新失败")
                if not silent:
                    messagebox.showwarning("检查更新", f"{error}\n\n请检查网络连接，或稍后手动重试。")
            return
        if not has_new:
            self.update_status_var.set("已是最新版本")
            if not silent:
                messagebox.showinfo("检查更新", f"当前已是最新版本 v{APP_VERSION}")
            return
        self.update_info = info
        self.update_source = source
        skipped = self.settings.get("skipped_version")
        if silent and skipped == info.get("version"):
            self.update_status_var.set(f"发现 v{info['version']}（已跳过）")
            return
        self.update_status_var.set(f"发现新版本 v{info['version']}")
        notes = str(info.get("notes", ""))
        if len(notes) > 50:
            notes = notes[:47] + "..."
        self.update_message.set(f"发现新版本 v{info['version']}：{notes}")
        self.update_banner.pack(fill=tk.X, before=self.stats_frame)

    def skip_update(self, info):
        if not info:
            return
        self.settings["skipped_version"] = info.get("version", "")
        self.save_settings()
        self.update_banner.pack_forget()
        self.update_status_var.set(f"已跳过 v{info.get('version')}")

    def _resolve_download_url(self, url):
        """把 GitHub 内容接口地址解析成最新提交对应的原始文件直链。"""
        parsed = urlparse(url)
        if parsed.netloc != "api.github.com" or "/contents/" not in parsed.path:
            return url
        cache = getattr(self, "_download_url_cache", {})
        if url in cache:
            return cache[url]
        resolved = url
        sha = ""
        # 优先走 GitHub API；限流时回退到 commits Atom feed 获取最新提交 SHA。
        try:
            commit_url = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/commits/{GITHUB_BRANCH}"
            with urlopen(Request(commit_url, headers={"User-Agent": f"MiaoShuCangJi/{APP_VERSION}"}), timeout=10) as resp:
                sha = str(json.loads(resp.read().decode("utf-8")).get("sha", ""))
        except Exception:
            sha = ""
        if not sha:
            try:
                feed_url = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/commits/{GITHUB_BRANCH}.atom"
                with urlopen(Request(feed_url, headers={"User-Agent": f"MiaoShuCangJi/{APP_VERSION}"}), timeout=10) as resp:
                    feed = resp.read().decode("utf-8", "ignore")
                match = re.search(r"/commit/([0-9a-f]{40})", feed)
                if match:
                    sha = match.group(1)
            except Exception:
                sha = ""
        if sha:
            rel_path = unquote(parsed.path).split("/contents/", 1)[1].lstrip("/")
            resolved = f"https://raw.githubusercontent.com/{GITHUB_OWNER}/{GITHUB_REPO}/{sha}/{quote(rel_path)}"
        cache[url] = resolved
        self._download_url_cache = cache
        return resolved

    def _download_mirrors(self, url):
        resolved = self._resolve_download_url(url)
        return [
            resolved,
            f"https://ghproxy.net/{resolved}",
            f"https://gh-proxy.com/{resolved}",
            f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/raw/refs/heads/{GITHUB_BRANCH}/dist/{quote(unquote(os.path.basename(urlparse(url).path)))}",
        ]

    @staticmethod
    def _download_headers(url, extra=None):
        headers = {"User-Agent": f"MiaoShuCangJi/{APP_VERSION}"}
        if urlparse(url).netloc == "api.github.com":
            headers["Accept"] = "application/vnd.github.raw"
        headers.update(extra or {})
        return headers

    def _http_get(self, url, headers=None, timeout=20):
        req = Request(url, headers=self._download_headers(url, headers))
        with urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.headers, resp.read()

    def _probe_download(self, url, expected_size=0):
        """探测镜像，只有返回真正 exe（以 MZ 开头）且大小合理的镜像才采用。"""
        last_error = None
        for mirror in self._download_mirrors(url):
            try:
                req = Request(mirror, headers=self._download_headers(mirror, {"Range": "bytes=0-1"}))
                with urlopen(req, timeout=10) as resp:
                    prefix = resp.read(2)
                    if prefix[:2] != b"MZ":
                        last_error = ValueError("镜像返回的不是 exe 文件")
                        continue
                    content_range = resp.headers.get("Content-Range", "")
                    if content_range and "/" in content_range:
                        total = int(content_range.split("/")[-1])
                        if not expected_size or total == int(expected_size):
                            return total, True
                        last_error = ValueError("镜像文件大小与清单不一致")
                        continue
                    # 无 Range 支持时以 Content-Length 为准（需与清单一致）
                    try:
                        length = int(resp.headers.get("Content-Length", "0"))
                    except ValueError:
                        length = 0
                    if not expected_size or length == int(expected_size):
                        return length, False
                    last_error = ValueError("镜像文件大小与清单不一致")
            except Exception as exc:
                last_error = exc
        raise ValueError(f"无法获取更新文件信息：{last_error}")

    def _download_segment(self, url, start, end, part_path, total_size):
        last_error = None
        expected = end - start + 1
        for mirror in self._download_mirrors(url):
            for _ in range(2):
                try:
                    req = Request(mirror, headers=self._download_headers(
                        mirror, {"Range": f"bytes={start}-{end}"}))
                    with urlopen(req, timeout=30) as resp, open(part_path, "wb") as f:
                        first_chunk = True
                        remaining = expected
                        while remaining > 0:
                            chunk = resp.read(min(128 * 1024, remaining))
                            if not chunk:
                                break
                            if first_chunk and start == 0 and not chunk[:2].startswith(b"MZ"):
                                raise IOError("镜像返回的不是 exe 文件")
                            first_chunk = False
                            f.write(chunk)
                            remaining -= len(chunk)
                    if os.path.getsize(part_path) == expected:
                        return
                    raise IOError("分段长度不一致")
                except Exception as exc:
                    last_error = exc
        raise ValueError(f"分段下载失败：{last_error}")

    def download_update(self, info):
        url = info["download_url"]
        expected_size = int(info.get("size") or 0)
        total_size, range_ok = self._probe_download(url, expected_size)
        if total_size and expected_size and total_size != expected_size:
            raise ValueError("更新文件大小与清单不一致")
        fd, temp_path = tempfile.mkstemp(prefix="miaoshucangji_update_", suffix=".exe")
        os.close(fd)
        try:
            if range_ok and total_size > 1024 * 1024:
                parts = []
                part_count = 5
                step = (total_size + part_count - 1) // part_count
                with ThreadPoolExecutor(max_workers=part_count) as pool:
                    futures = []
                    for index in range(part_count):
                        start = index * step
                        end = min(total_size - 1, (index + 1) * step - 1)
                        if start > end:
                            continue
                        part = f"{temp_path}.part{index}"
                        parts.append(part)
                        futures.append(pool.submit(self._download_segment, url, start, end, part, total_size))
                    for future in as_completed(futures):
                        future.result()
                with open(temp_path, "wb") as out:
                    for part in parts:
                        with open(part, "rb") as f:
                            shutil.copyfileobj(f, out)
                        os.remove(part)
            else:
                last_error = None
                for mirror in self._download_mirrors(url):
                    try:
                        _, _, data = self._http_get(mirror, timeout=120)
                        with open(temp_path, "wb") as f:
                            f.write(data)
                        break
                    except Exception as exc:
                        last_error = exc
                else:
                    raise ValueError(f"更新文件下载失败：{last_error}")

            if os.path.getsize(temp_path) != expected_size:
                raise ValueError("更新文件大小校验失败")
            with open(temp_path, "rb") as f:
                if f.read(2) != b"MZ":
                    raise ValueError("更新文件不是有效的 Windows 程序")
                f.seek(0)
                sha = hashlib.sha256(f.read()).hexdigest()
            if sha.lower() != str(info["sha256"]).lower():
                raise ValueError("更新文件 SHA256 校验失败")
            return temp_path
        except Exception:
            if os.path.exists(temp_path):
                os.remove(temp_path)
            raise

    def start_update(self):
        if not self.update_info:
            messagebox.showinfo("提示", "请先检查更新")
            return
        if getattr(self, "_downloading_update", False):
            return
        self._downloading_update = True
        self.update_status_var.set("正在下载更新…")
        self.update_message.set("正在下载更新，请保持网络连接…")
        info = self.update_info

        def worker():
            try:
                temp_path = self.download_update(info)
                self.root.after(0, lambda: self._install_update(temp_path, info))
            except Exception as exc:
                self.root.after(0, lambda: self._update_failed(str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _update_failed(self, reason):
        self._downloading_update = False
        self.update_status_var.set("更新失败")
        self.update_message.set("更新失败，请点击“立即更新”重试。")
        messagebox.showerror("更新失败", f"更新失败：{reason}\n\n当前软件和数据未受影响。")

    def _install_update(self, temp_path, info):
        try:
            if not getattr(sys, "frozen", False):
                target = os.path.join(self.app_dir, "喵数仓记_新版.exe")
                shutil.copy2(temp_path, target)
                os.remove(temp_path)
                self._downloading_update = False
                messagebox.showinfo("更新已下载", f"新版已下载到：\n{target}\n\n源码运行模式不会自动替换程序。")
                return

            current = os.path.abspath(sys.executable)
            backup = current + ".bak"
            if os.path.exists(backup):
                os.remove(backup)
            os.rename(current, backup)
            try:
                shutil.copy2(temp_path, current)
                with open(current, "rb") as f:
                    if f.read(2) != b"MZ":
                        raise IOError("替换后的程序无效")
                if os.path.getsize(current) != int(info["size"]):
                    raise IOError("替换后的程序大小不一致")
            except Exception:
                if os.path.exists(current):
                    os.remove(current)
                os.rename(backup, current)
                raise
            finally:
                if os.path.exists(temp_path):
                    os.remove(temp_path)
            self._downloading_update = False
            self.update_banner.pack_forget()
            self.update_status_var.set(f"已更新到 v{info['version']}，等待重启")
            if messagebox.askyesno("更新完成", f"已更新到 v{info['version']}。\n\n是否立即重启软件？"):
                self.restart_app()
            else:
                messagebox.showinfo("稍后重启", "请在方便时重新打开软件，新版即可生效。")
        except Exception as exc:
            self._update_failed(str(exc))

    def restart_app(self):
        env = os.environ.copy()
        for key in ("_MEIPASS2", "_PYI_APPLICATION_HOME_DIR", "_PYI_ARCHIVE_FILE"):
            env.pop(key, None)
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        subprocess.Popen([os.path.abspath(sys.executable)], env=env)
        self.root.destroy()
        threading.Timer(3.0, lambda: os._exit(0)).start()


def main():
    # 确保图片目录存在
    os.makedirs(os.path.join(os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__)), "record_images"), exist_ok=True)

    root = tk.Tk()
    try:
        root.iconbitmap("application-note.ico")
    except Exception as e:
        print(f"无法加载图标文件: {e}")

    app = InventoryApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()