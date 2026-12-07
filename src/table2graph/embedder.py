import logging
import os
from langchain_openai import OpenAIEmbeddings
import re
from termcolor import colored
import dotenv
from neo4j import GraphDatabase
from langchain_neo4j import Neo4jVector
from neo4j_graphrag.indexes import create_vector_index, upsert_vectors, drop_index_if_exists, create_fulltext_index


# setup logger config
logger = logging.getLogger("neo4j_graphrag")
logging.basicConfig(format="%(asctime)s - %(message)s")
logger.setLevel(logging.DEBUG)

PROPERTIES = []
FILTERABLE_PROPERTIES = []

class Indexer:
    def __init__(self, 
        driver, 
        index_name: str, 
        embedding_node_property: str, 
        text_node_property: str, 
        embedding_node_label: str, 
        properties_to_embed: list[str] = None, 
        filterable_properties: list[str] = None, 
        similarity_function = "cosine",
    ):

        self.embedding_model = OpenAIEmbeddings(model=os.getenv('EMBEDDER_MODEL'), dimensions=os.getenv('EMBEDDER_DIMENSIONS'))
        self.vector_dimension = self.embedding_model.dimensions
        self.driver = driver
        self.index_name = index_name
        self.text_node_property = text_node_property
        self.embedding_node_property = embedding_node_property
        self.embedding_node_label = embedding_node_label
        self.filterable_properties = filterable_properties if filterable_properties is not None else []
        self.properties_to_embed = properties_to_embed if properties_to_embed is not None else []
        self.similarity_function = similarity_function

    def embed(self):

        logger.info(colored(f'Embedding {self.text_node_property} properties for nodes with label {self.embedding_node_label}', 'yellow'))

        if self.embedding_node_label == '__Embedding__':
            _, _, _ = self.driver.execute_query(f"""
                MATCH (n) WHERE NOT $embedding_label IN labels(n) 
                SET n:{self.embedding_node_label}
                """,
                parameters_={'embedding_label': self.embedding_node_label}
            ) 

        Neo4jVector.from_existing_graph(
            embedding = self.embedding_model,
            url=os.getenv('NEO4J_URI'),
            username=os.getenv('NEO4J_USERNAME'),
            password=os.getenv('NEO4J_PASSWORD'),
            index_name = self.index_name,
            node_label = self.embedding_node_label,
            text_node_properties = [self.text_node_property],
            embedding_node_property = self.embedding_node_property
        )
        logger.info(colored(f'Embedding {self.text_node_property} properties completed', 'green'))

    def create(self):

        if self.similarity_function is not None:
            logger.info(colored(f'Creating vector index {self.index_name}', 'yellow'))
            create_vector_index(
                driver = self.driver, 
                name = self.index_name,
                label = self.embedding_node_label,
                embedding_property = self.embedding_node_property,
                dimensions=self.vector_dimension,
                similarity_fn=self.similarity_function,
                filterable_properties=self.filterable_properties
            )
        else:
            logger.info(colored(f'Creating fulltext index {self.index_name}', 'yellow'))
            create_fulltext_index(
                driver = self.driver,
                name = self.index_name+'_FULLTEXT',
                label = self.embedding_node_label,
                node_properties = [self.text_node_property],
                fail_if_exists = True
            )

        logger.info(colored(f'Index {self.index_name} created', 'green'))

    def drop(self):
        drop_index_if_exists(driver=self.driver, name=self.index_name)

    def get_node_properties(self, label):

        records, _, _ = self.driver.execute_query(f"""
                MATCH (n:$label)
                RETURN keys(n) AS properties LIMIT 1
            """,
            parameters_={'label': label}
        )

        properties = records[0].data()['properties']

        return properties

    def create_text_property(self):

        logger.info(colored(f'Creating text property {self.text_node_property} for nodes', 'yellow'))
        records, _, _ = self.driver.execute_query("""
            MATCH (n) WHERE n[$text_node_property] IS NULL
            RETURN n, elementId(n) AS id, keys(n) AS properties
        """,
            parameters_={'text_node_property': self.text_node_property}
        )

        for record in records:
            text = ''
            properties = record.data()['properties']
            for p in properties:
                #if p in self.properties_to_embed:
                try :
                    if isinstance(record.data()['n'][p], list):
                        val = ', '.join([str(v) for v in record.data()['n'][p]])
                    else:
                        val = record.data()['n'][p]
                    val = re.sub('\'', ' ', str(val))
                    p = re.sub('_', ' ', p)
                    text = text + f'{p}: {val}\n'
                except KeyError:
                    logger.warning(colored(f'Property {p} not found in node {record.data()["id"]}', 'red'))
            
            idx = record.data()['id']

            results = self.driver.execute_query("""
                MATCH (n) WHERE elementId(n) = $id
                SET n._text = $text
            """, 
                parameters_={'id': idx, 'text': text}
            )

        logger.info(colored(f'Text property {self.text_node_property} created for nodes {results.summary.counters}', 'green'))

    def index(self):
        self.create_text_property()
        #self.drop()
        self.embed()
        self.create()


if __name__ == '__main__':

    load_status = dotenv.load_dotenv(os.path.abspath('.neo4j-env'))
    if load_status is False:
        raise RuntimeError(colored('Environment variables not loaded.', 'red'))
    driver = GraphDatabase.driver(os.getenv('NEO4J_URI'), auth=(os.getenv('NEO4J_USERNAME'), os.getenv('NEO4J_PASSWORD')))

    vector_indexer = Indexer(driver=driver, 
        index_name='VECTOR_INDEX', 
        embedding_node_property='_embedding', 
        text_node_property='_text', 
        embedding_node_label='__Embedding__',
        #filterable_properties=FILTERABLE_PROPERTIES,
        #properties_to_embed=PROPERTIES,
        similarity_function = 'cosine'
    )
    vector_indexer.index()

    fulltext_indexer = Indexer(driver=driver, 
        index_name='FULLTEXT_INDEX', 
        embedding_node_property='_embedding', 
        text_node_property='_text', 
        embedding_node_label='__Embedding__',
        #filterable_properties=FILTERABLE_PROPERTIES,
        #properties_to_embed=PROPERTIES,
        similarity_function = None
    )
    fulltext_indexer.index()
