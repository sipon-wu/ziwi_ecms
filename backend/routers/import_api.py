"""知微能碳 — 数据导入 API"""
from fastapi import APIRouter, UploadFile, File, Depends
from fastapi.responses import FileResponse
from db import ok, err
from auth import require_perm_user, write_op_log
from data_import import (import_excel, generate_template_excel, list_importable_tables,
                         TEMPLATES, log_import, list_import_logs)
import tempfile, os

router = APIRouter(prefix="/api/import", tags=["数据导入"])


@router.get("/tables")
def import_tables_list():
    return ok({"tables": list_importable_tables()})


@router.get("/logs")
def import_logs_list(limit: int = 20):
    """导入历史记录（原 import_logs 表缺失导致导入无留痕，现已建表并写入）"""
    return ok({"items": list_import_logs(limit)})


@router.post("/{table_name}")
async def import_table(table_name: str, file: UploadFile = File(...),
                       op: dict = Depends(require_perm_user("edit_config"))):
    who = op.get("real_name") or op.get("username")
    if not file.filename.endswith((".xlsx", ".xls")):
        log_import(table_name, file.filename, 0, "failed", "仅支持 .xlsx 格式", who)
        return err("仅支持 .xlsx 格式")
    suffix = ".xlsx" if file.filename.endswith(".xlsx") else ".xls"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        content = await file.read()
        tmp.write(content)
        tmp_path = tmp.name
    try:
        result, error = import_excel(tmp_path, table_name)
        if error:
            log_import(table_name, file.filename, 0, "failed", error, who)
            write_op_log(op, "数据导入失败", table_name, f"文件={file.filename} 原因={error}")
            return err(str(error))
        imported = (result or {}).get("imported", 0)
        skipped = (result or {}).get("skipped", 0) or 0
        status = "success" if imported and not skipped else ("partial" if imported else "failed")
        log_import(table_name, file.filename, imported, status,
                   f"跳过 {skipped} 行" if skipped else "", who)
        write_op_log(op, "数据导入", table_name,
                     f"文件={file.filename} 导入{imported}条 状态={status}")
        return ok(result)
    finally:
        try:
            os.unlink(tmp_path)
        except:
            pass


@router.get("/{table_name}/template")
def download_template(table_name: str):
    if table_name not in TEMPLATES:
        return err(f"不支持的表名：{table_name}")
    wb = generate_template_excel(table_name)
    if wb is None:
        return err("生成模板失败")
    tmp_path = os.path.join(tempfile.gettempdir(), f"template_{table_name}.xlsx")
    wb.save(tmp_path)
    info = TEMPLATES[table_name]
    return FileResponse(tmp_path, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        filename=f"知微能碳-导入模板-{info['title']}.xlsx")
