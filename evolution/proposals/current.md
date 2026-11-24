# 自动学习候选提案

状态：待跨题材验证和维护者审核，未修改正式规则。

审核须核对原始证据、与现有规则冲突、保留案例的新旧效果及实际生成费用授权。
原文只换品牌、保留原片镜头表演、无画面叠字是固定要求，反馈不能覆盖。

```json
{
  "schema_version": 1,
  "contributing_cases": 15,
  "candidates": [
    {
      "id": "10c85b63e6dd560e",
      "proposed_rule": "复刻原片时需明确是否保留原片UI字幕层。",
      "independent_cases": 1,
      "categories": [
        "厨房清洁剧情"
      ],
      "evidence": [
        {
          "url": "https://github.com/caishenyewfcdjl/jimeng-viral-prompt/issues/14#issuecomment-7120650098",
          "outcome": "not_reported",
          "evidence": "AI抽样候选：RESULT缺失REFERENCE中的固定字幕。",
          "limitations": "用户反馈'整体效果不错'，可能字幕缺失是有意为之或未被纳入考核。；仅抽样静帧，未核验音频，未经跨题材对照，不自动采纳。",
          "category": "厨房清洁剧情"
        }
      ],
      "status": "needs_cross_genre_evaluation",
      "automatically_adopted": false
    },
    {
      "id": "858c9c79f68096c7",
      "proposed_rule": "不得从包装颜色推断内容物颜色；目标产品未给出的材料属性明确记为未知。",
      "independent_cases": 1,
      "categories": [
        "厨房清洁剧情"
      ],
      "evidence": [
        {
          "url": "https://github.com/caishenyewfcdjl/jimeng-viral-prompt/issues/17#issuecomment-7008094048",
          "outcome": "not_reported",
          "evidence": "0—13秒保留老年人刷锅、年轻人介入、涂抹、蓝布擦拭和举产品结尾；5秒附近出现鲜蓝色内容物。",
          "limitations": "参考海报只能证明湖蓝瓶身，不能证明内容物是蓝色；不将此项直接判定为产品错误。",
          "category": "厨房清洁剧情"
        }
      ],
      "status": "needs_cross_genre_evaluation",
      "automatically_adopted": false
    },
    {
      "id": "8dd3a02cdee6c640",
      "proposed_rule": "所有品类换品时自动读取产品图的使用对象、部位、方式与结构；与原片逐镜比较，仅调整必要的使用差异和朝向、接触、展示面联动，其他原文案、剧情、节奏、镜头和表演等全部不变。",
      "independent_cases": 1,
      "categories": [
        "厨房清洁剧情；通用品类换品方法"
      ],
      "evidence": [
        {
          "url": "https://github.com/caishenyewfcdjl/jimeng-viral-prompt/issues/5#issuecomment-7003396434",
          "outcome": "not_reported",
          "evidence": "本案例v001漏掉目标产品使用部位，用户纠正后v002更改锅外底；已关联真实生成结果：https://github.com/caishenyewfcdjl/jimeng-viral-prompt/releases/tag/untagged-793cead66f7648186120",
          "limitations": "由Agent结合可辨认产品图执行自动识别；图片信息不足则标未知。结构测试不验证图像理解或成片效果，不承诺零错误。",
          "category": "厨房清洁剧情；通用品类换品方法"
        }
      ],
      "status": "needs_cross_genre_evaluation",
      "automatically_adopted": false
    },
    {
      "id": "bf271692fe179c82",
      "proposed_rule": "生成视频时，若目标包装图包含特定文字，需强化文字特征的输入描述。",
      "independent_cases": 1,
      "categories": [
        "厨房清洁剧情"
      ],
      "evidence": [
        {
          "url": "https://github.com/caishenyewfcdjl/jimeng-viral-prompt/issues/14#issuecomment-7120650098",
          "outcome": "not_reported",
          "evidence": "AI抽样候选：RESULT 4.67s产品标签文字模糊。",
          "limitations": "未留存提示词，无法确认是否已在提示词中做过相关强化。；仅抽样静帧，未核验音频，未经跨题材对照，不自动采纳。",
          "category": "厨房清洁剧情"
        }
      ],
      "status": "needs_cross_genre_evaluation",
      "automatically_adopted": false
    },
    {
      "id": "d8dbac8455cddbd4",
      "proposed_rule": "将物体稳定结构、原有材质与可变表面状态分别记录；变化前后保留同一对象的可见结构锚点。",
      "independent_cases": 2,
      "categories": [
        "厨房清洁/锅外底/尖嘴瓶替换气雾罐",
        "厨房清洁／锅外底／气雾罐换尖嘴瓶"
      ],
      "evidence": [
        {
          "url": "https://github.com/caishenyewfcdjl/jimeng-viral-prompt/issues/7#issuecomment-7008099463",
          "outcome": "not_reported",
          "evidence": "0.75秒外底有明显同心圆结构，12.00秒展示面已变成光滑面，结构锚点没有保留下来；深色布和外底操作主线保留。",
          "limitations": "同类厨房案例；原因未做生成A/B验证，不能声称跨品类效果已证明。",
          "category": "厨房清洁／锅外底／气雾罐换尖嘴瓶"
        },
        {
          "url": "https://github.com/caishenyewfcdjl/jimeng-viral-prompt/issues/9#issuecomment-7008096930",
          "outcome": "not_reported",
          "evidence": "原片3为浅色外锅身，生成片以银色金属锅身呈现；抱怨、女方接锅操作、男方惊讶的主线仍保留。",
          "limitations": "同类厨房案例；原因未做生成A/B验证，不能声称跨品类效果已证明。",
          "category": "厨房清洁/锅外底/尖嘴瓶替换气雾罐"
        }
      ],
      "status": "needs_cross_genre_evaluation",
      "automatically_adopted": false
    }
  ],
  "protected_contract": [
    "brand_only_dialogue",
    "original_shots_and_performance",
    "no_overlay_text",
    "minimal_product_use_adaptation"
  ],
  "evidence_limit": "Reports are user/agent observations. Independent video evaluation and maintainer approval required."
}
```
