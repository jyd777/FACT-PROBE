"""
原子计算器模块 - 精简版
只保留最基础的原子计算函数
"""

from typing import Dict, List, Any, Union
import math


class NumberCleaner:
    """数值清洗器"""
    
    @staticmethod
    def clean(value: Any) -> float:
        """
        清洗数值，处理各种格式
        
        Args:
            value: 原始值（可能是字符串或数字）
            
        Returns:
            float: 清洗后的浮点数
        """
        if value is None:
            return None
        
        if isinstance(value, (int, float)):
            return float(value)
        
        if isinstance(value, str):
            # 移除逗号、空格
            value = value.replace(',', '').replace(' ', '')
            
            # 处理括号表示负数 (如 "(14,02)" 表示 -14.02)
            is_negative = value.startswith('(') and value.endswith(')')
            if is_negative:
                value = value[1:-1]
            
            try:
                result = float(value)
                return -result if is_negative else result
            except (ValueError, TypeError):
                return None
        
        return None


class AtomicCalculators:
    """原子计算器集合 - 只包含最基础的原子函数"""
    
    def __init__(self):
        self.cleaner = NumberCleaner()
    
    def _clean_series(self, values: List[Any]) -> List[float]:
        """将序列清洗为浮点数列表"""
        if values is None:
            return []
        clean_values = []
        for v in values:
            cleaned = self.cleaner.clean(v)
            if cleaned is not None:
                clean_values.append(cleaned)
        return clean_values
    
    def _prepare_window(self, values: List[Any], window: int, min_points: int = 1) -> List[float]:
        """清洗并截取窗口数据"""
        if not isinstance(window, int) or window <= 0:
            raise ValueError("window 必须是正整数")
        clean_values = self._clean_series(values)
        if len(clean_values) < window:
            raise ValueError("数据长度不足以计算指定窗口")
        window_values = clean_values[-window:]
        if len(window_values) < min_points:
            raise ValueError("窗口数据量不足以计算")
        return window_values
    
    # ============ 基础运算 ============
    
    def add(self, a: Any, b: Any) -> float:
        """加法"""
        a_clean = self.cleaner.clean(a)
        b_clean = self.cleaner.clean(b)
        if a_clean is None or b_clean is None:
            raise ValueError("加法操作需要有效的数值")
        return a_clean + b_clean
    
    def subtract(self, a: Any, b: Any) -> float:
        """减法"""
        a_clean = self.cleaner.clean(a)
        b_clean = self.cleaner.clean(b)
        if a_clean is None or b_clean is None:
            raise ValueError("减法操作需要有效的数值")
        return a_clean - b_clean
    
    def multiply(self, a: Any, b: Any) -> float:
        """乘法"""
        a_clean = self.cleaner.clean(a)
        b_clean = self.cleaner.clean(b)
        if a_clean is None or b_clean is None:
            raise ValueError("乘法操作需要有效的数值")
        return a_clean * b_clean
    
    def divide(self, a: Any, b: Any) -> float:
        """除法"""
        a_clean = self.cleaner.clean(a)
        b_clean = self.cleaner.clean(b)
        if a_clean is None or b_clean is None:
            raise ValueError("除法操作需要有效的数值")
        if b_clean == 0:
            raise ValueError("除数不能为零")
        return a_clean / b_clean
    
    # ============ 统计计算 ============
    
    def mean(self, values: List[Any]) -> float:
        """计算平均值"""
        clean_values = self._clean_series(values)
        if not clean_values:
            raise ValueError("平均值计算需要有效的数值列表")
        return sum(clean_values) / len(clean_values)
    
    def max_value(self, values: List[Any]) -> float:
        """找最大值"""
        clean_values = self._clean_series(values)
        if not clean_values:
            raise ValueError("最大值计算需要有效的数值列表")
        return max(clean_values)
    
    def min_value(self, values: List[Any]) -> float:
        """找最小值"""
        clean_values = self._clean_series(values)
        if not clean_values:
            raise ValueError("最小值计算需要有效的数值列表")
        return min(clean_values)
    
    def sum_values(self, values: List[Any]) -> float:
        """求和"""
        clean_values = self._clean_series(values)
        if not clean_values:
            raise ValueError("求和计算需要有效的数值列表")
        return sum(clean_values)
    
    # ============ 比较计算 ============
    
    def compare_greater_than(self, a: Any, b: Any) -> bool:
        """判断a是否大于b"""
        a_clean = self.cleaner.clean(a)
        b_clean = self.cleaner.clean(b)
        if a_clean is None or b_clean is None:
            raise ValueError("比较操作需要有效的数值")
        return a_clean > b_clean
    
    def compare_less_than(self, a: Any, b: Any) -> bool:
        """判断a是否小于b"""
        a_clean = self.cleaner.clean(a)
        b_clean = self.cleaner.clean(b)
        if a_clean is None or b_clean is None:
            raise ValueError("比较操作需要有效的数值")
        return a_clean < b_clean
    
    def compare_equal(self, a: Any, b: Any, tolerance: float = 0.01) -> bool:
        """
        判断两个值是否相等（考虑容差）
        
        Args:
            a: 值a
            b: 值b
            tolerance: 容差值
            
        Returns:
            bool: 是否相等
        """
        a_clean = self.cleaner.clean(a)
        b_clean = self.cleaner.clean(b)
        if a_clean is None or b_clean is None:
            return False
        return abs(a_clean - b_clean) <= tolerance
    
    def _to_bool(self, value: Any) -> bool:
        """
        将任意输入转换为布尔值。优先使用原始布尔；否则尝试数值清洗；
        对无法解析的非空字符串/对象按 Python 真值逻辑处理。
        """
        if isinstance(value, bool):
            return value
        cleaned = self.cleaner.clean(value)
        if cleaned is None:
            return bool(value)
        return cleaned != 0
    
    def and_op(self, a: Any, b: Any) -> bool:
        """
        布尔与逻辑，兼容布尔值/数值/字符串等输入。
        """
        return self._to_bool(a) and self._to_bool(b)
    
    def or_op(self, a: Any, b: Any) -> bool:
        """
        布尔或逻辑，兼容布尔值/数值/字符串等输入。
        """
        return self._to_bool(a) or self._to_bool(b)
    
    def within_range(self, value: Any, min_val: Any, max_val: Any) -> bool:
        """
        判断值是否在指定范围内
        
        Args:
            value: 要判断的值
            min_val: 最小值
            max_val: 最大值
            
        Returns:
            bool: 是否在范围内
        """
        value_clean = self.cleaner.clean(value)
        min_clean = self.cleaner.clean(min_val)
        max_clean = self.cleaner.clean(max_val)
        
        if None in [value_clean, min_clean, max_clean]:
            return False
        
        return min_clean <= value_clean <= max_clean
    
    # ============ 基础财务计算 ============
    
    def rate_of_change(self, current: Any, previous: Any) -> float:
        """变化率 (current - previous) / previous"""
        current_clean = self.cleaner.clean(current)
        previous_clean = self.cleaner.clean(previous)
        if current_clean is None or previous_clean is None:
            raise ValueError("变化率计算需要有效的数值")
        if previous_clean == 0:
            raise ValueError("前期值不能为零")
        return (current_clean - previous_clean) / previous_clean
    
    def percentage_ratio(self, numerator: Any, denominator: Any) -> float:
        """
        百分比率：分子 / 分母 * 100
        
        Args:
            numerator: 分子
            denominator: 分母
            
        Returns:
            float: 百分比
        """
        return self.divide(numerator, denominator) * 100
