import asyncio
import logging
from functools import lru_cache
from datetime import datetime
from typing import Any, Dict, Optional, Union

from notion_client import Client

from app.models.rest_record import RestRecord
from app.schemas.rest_record import RestRecord as RestRecordSchema
from app.services.rest_sessions import CN_TIMEZONE


@lru_cache(maxsize=1)
def _client(token: str) -> Client:
    """每个进程复用同步客户端的 HTTP 连接池。"""
    return Client(auth=token, timeout_ms=30_000)


class NotionService:

    def __init__(self, token: str):
        """
        初始化 Notion 服务
        
        Args:
            token: Notion API token
        """
        self.client = _client(token)

    async def create_page(
            self,
            database_id: str,
            properties: Dict[str, Any],
            title_property: Optional[str] = None,
            title_content: Optional[str] = None) -> Optional[str]:
        """
        创建 Notion 页面
        
        Args:
            database_id: 数据库 ID
            properties: 属性数据，格式为 {属性名: {类型: 值}}
            title_property: 标题属性名，如果不提供则使用第一个属性
            title_content: 标题内容，如果不提供则使用属性名
            
        Returns:
            Notion 页面 ID，如果失败返回 None
        """
        try:
            # 构建页面数据
            page_data = {
                "parent": {
                    "database_id": database_id
                },
                "properties": {}
            }

            # 处理属性
            for prop_name, prop_data in properties.items():
                if prop_name == title_property:
                    # 处理标题属性
                    page_data["properties"][prop_name] = {
                        "title": [{
                            "text": {
                                "content": title_content or prop_name
                            }
                        }]
                    }
                else:
                    # 处理其他属性
                    page_data["properties"][prop_name] = self._format_property(
                        prop_data)

            # 如果没有指定标题属性，使用第一个属性作为标题
            if not title_property and properties:
                first_prop = next(iter(properties.items()))
                page_data["properties"][first_prop[0]] = {
                    "title": [{
                        "text": {
                            "content": title_content or first_prop[0]
                        }
                    }]
                }

            return await self.create_page_from_payload(page_data)
        except Exception as error:
            logging.warning("Notion 属性转换失败：%s", type(error).__name__)
            return None

    async def create_page_from_payload(self, payload: Dict[str, Any]) -> Optional[str]:
        """转发已校验并持久化的 Notion 页面创建载荷。"""
        try:
            response = await asyncio.to_thread(self.client.pages.create, **payload)
            return response.get("id")
        except Exception as error:
            logging.warning("Notion 请求失败：%s", type(error).__name__)
            return None

    def _format_property(self, prop_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        格式化属性数据
        
        Args:
            prop_data: 属性数据，格式为 {类型: 值}
            
        Returns:
            格式化后的属性数据
        """
        prop_type = prop_data.get("type")
        value = prop_data.get("value")

        if prop_type == "title":
            return {"title": [{"text": {"content": str(value)}}]}
        elif prop_type == "text":
            return {"rich_text": [{"text": {"content": str(value)}}]}
        elif prop_type == "number":
            return {"number": float(value) if value is not None else None}
        elif prop_type == "date":
            if isinstance(value, (int, float)):
                # 如果是时间戳，转换为 ISO 格式
                value = datetime.fromtimestamp(value).isoformat()
            return {"date": {"start": value}}
        elif prop_type == "select":
            return {"select": {"name": str(value)}}
        else:
            raise ValueError(f"不支持的属性类型: {prop_type}")

    async def add_rest_record(
        self, database_id: str, record: Union[Dict[str, Any], RestRecord,
                                              RestRecordSchema]
    ) -> Optional[str]:
        """
        添加休息记录到 Notion 数据库
        
        Args:
            database_id: 数据库 ID
            record: 休息记录数据，可以是字典、RestRecord 模型或 RestRecordSchema
            
        Returns:
            Notion 页面 ID，如果失败返回 None
        """
        # 统一转换为字典格式
        if hasattr(record, "model_dump"):  # Pydantic v2
            record_dict = record.model_dump(by_alias=False,
                                            exclude_unset=False)
        elif hasattr(record, "__dict__"):  # SQLAlchemy ORM
            record_dict = {
                k: v
                for k, v in record.__dict__.items() if not k.startswith("_")
            }
        else:
            record_dict = record

        # ORM 使用 Unix 秒，响应模型使用带时区的 datetime。按同一北京时间生成日期与月份。
        if "rest_time" not in record_dict:
            local_time = datetime.now(CN_TIMEZONE)
        else:
            value = record_dict["rest_time"]
            local_time = (value.astimezone(CN_TIMEZONE) if isinstance(value, datetime)
                          else datetime.fromtimestamp(value, tz=CN_TIMEZONE))
        month = record_dict.get("month_str") or local_time.strftime("%m月")
        properties = {
            "月份": {"type": "title", "value": month},
            "日期": {
                "type": "date",
                "value": local_time.date().isoformat()
            },
            "城市": {
                "type": "text",
                "value": record_dict.get("city") or ""
            },
            "经度": {
                "type": "number",
                "value": record_dict.get("longitude")
            },
            "纬度": {
                "type": "number",
                "value": record_dict.get("latitude")
            },
            "记录时间": {
                "type": "date",
                "value": local_time.isoformat(timespec="seconds")
            },
            "WiFi": {
                "type": "text",
                "value": record_dict.get("wifi_name") or ""
            }
        }

        return await self.create_page(
            database_id=database_id,
            properties=properties,
            title_property="月份",
            title_content=month)
