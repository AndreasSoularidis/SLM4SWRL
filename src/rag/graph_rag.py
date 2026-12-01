import re
from typing import List
from langchain_core.prompts import ChatPromptTemplate
from langchain_ollama import ChatOllama
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field
from utils.model_provider import ModelProvider
from infrastructure.neo4j_connector import Neo4jConnector
from utils.prompt_templates import CustomPromptTemplates

class Entities(BaseModel):
  """Identifying information about entities."""
  names: List[str] = Field(
      ...,
      description="FIND and RETURN ALL the ontology concepts such as entities and relationships that appear in the text",
  )

class RAGEngineInterface:
  @staticmethod
  def get_entities(self, question: str, onto_classes: str = None) -> str:
    pass

class GraphRAG(RAGEngineInterface):
  def __init__(self,
               model_name: str,
               temperature: float, 
               neo4j_connector: Neo4jConnector,
               mode: str = "LOCAL"):
    self.neo4j_connector = neo4j_connector
    if mode == "LOCAL":
      self.retriever_llm = ChatOllama(model=ModelProvider().get_model(model_name), temperature=temperature, reasoning=False)
    else:
      self.retriever_llm = ChatOpenAI(model=ModelProvider().get_model(model_name), temperature=temperature)

  def extract_entities_from_text(self, question: str, onto_classes: str):
    system_prompt = CustomPromptTemplates().retreiver_system
    prompt_template = CustomPromptTemplates().retreiver_prompt
    prompt = ChatPromptTemplate.from_messages(
      [
        {
          'role': 'system',
          'content': system_prompt,
        },
        {
          'role': 'user',
          'content': prompt_template,
        }
      ]
    )
    chain = prompt | self.retriever_llm.with_structured_output(Entities, method="json_schema")
    response = chain.invoke({"question": question, "context": onto_classes})
    return response

  def breakCamelCaseEntities(self, entity: str) -> str:
    return re.sub(r'(?<!^)(?=[A-Z])', ' ', entity)

  def escapeLuceneQuery(self, text: str) -> str:
    """Escape Lucene special characters so the fulltext query parser doesn't choke on them."""
    special_chars = r'+-&|!(){}[]^"~*?:\/'
    escaped = re.sub(r'([' + re.escape(special_chars) + r'])', r'\\\1', text)
    return escaped.strip()

  def get_entities(self, question: str, onto_classes: str) -> str:
    results_set = set()
    entities = self.extract_entities_from_text(question, onto_classes)
    for entity in entities.names:
      search_query = self.escapeLuceneQuery(self.breakCamelCaseEntities(entity))
      if not search_query:
        continue
      # print(f"DEBUG: Searching for '{entity}' -> '{search_query}'")
      
      response = self.neo4j_connector.query(
        """ CALL db.index.fulltext.queryNodes('ontology', $query, {limit: 4})
          YIELD node, score
          CALL (node) {
            MATCH (node)-[r]->(neighbor)
            WHERE NOT node.uri STARTS WITH 'bnode://' AND NOT neighbor.uri STARTS WITH 'bnode://'
            RETURN node AS s, r, neighbor AS o
            UNION
            MATCH (node)<-[r]-(neighbor)
            WHERE NOT node.uri STARTS WITH 'bnode://' AND NOT neighbor.uri STARTS WITH 'bnode://'
            RETURN neighbor AS s, r, node AS o
            UNION
            // properties that use the node as domain/range → their other domain/range
            MATCH (node)<-[:rdfs__domain|rdfs__range]-(prop)-[r:rdfs__domain|rdfs__range]->(other)
            WHERE other <> node
              AND NOT prop.uri STARTS WITH 'bnode://' AND NOT other.uri STARTS WITH 'bnode://'
            RETURN prop AS s, r, other AS o
          }
          WITH s, r, o, score
          RETURN
          ':' + CASE WHEN s.uri CONTAINS '#' THEN split(s.uri,'#')[-1] ELSE split(s.uri,'/')[-1] END
          + '  ' + replace(type(r), '__', ':') + '  ' +
          ':' + CASE WHEN o.uri CONTAINS '#' THEN split(o.uri,'#')[-1] ELSE split(o.uri,'/')[-1] END + ' .'
          AS output, score;
        """,
        {"query": search_query},
      )
      # print(f"DEBUG: Query returned {len(response)} results for '{entity}'")
      for el in response:
        results_set.add(el['output'])

    result_list = sorted(list(results_set))
    results = "\n".join(result_list)
    # print(f"DEBUG: Final RAG results ({len(result_list)} items):\n{results}\n")
    return results