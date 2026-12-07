import graphviz

g = graphviz.Digraph('CreditClarity', format='png')
g.attr(rankdir='TB', bgcolor='white', fontname='Helvetica', pad='0.4', nodesep='0.3', ranksep='0.5')
g.attr('node', fontname='Helvetica', fontsize='11')
g.attr('edge', fontname='Helvetica', fontsize='9', color='#5b6b85')

NAVY = "#0F2744"
BLUE = "#2F6FED"
GREEN = "#1F9D55"
AMBER = "#C07A00"
RED = "#C0392B"
PURPLE = "#7B4FE0"
GREY = "#e2e6ee"

def node(name, label, color, shape='box', fill='white'):
    g.node(name, label, shape=shape, style='filled,rounded' if shape=='box' else 'filled',
           color=color, fillcolor=fill, fontcolor=NAVY, penwidth='1.6')

with g.subgraph(name='cluster_data') as c:
    c.attr(label='Data Layer (SQLite)', style='rounded', color=GREY, fontcolor='#6b7688', fontsize='11')
    node('applicants', 'Applicant Signals\n(utility/phone history)', BLUE)
    node('kb', 'Resolved Case\nKnowledge Base', BLUE)

node('fairness', 'Training-Time Fairness Audit\n(4/5ths rule by group)', PURPLE, shape='note', fill='#f1ebfd')
node('triage', 'Triage Agent\n(ensemble model +\ngroup fairness check)', GREEN)
node('explain', 'Explanation Agent\n(precedent retrieval +\nClaude-drafted explanation)', GREEN)
node('compliance', 'Compliance Agent\n(fairness + score +\nadvice-language gate)', AMBER)
node('escalation', 'Escalation Agent\n(routes final status)', AMBER)

node('human', 'Compliance\nReviewer', RED, shape='ellipse', fill='#fdecec')
node('auto', 'Auto-Sent to\nConsumer', GREEN, shape='ellipse', fill='#e6f6ec')
node('audit', 'Audit Trail\n(every step logged)', NAVY, shape='note', fill='#eef1f7')
node('dash', 'Dashboard\n(Flask + JS)', BLUE, shape='component', fill='#eaf1ff')

g.edge('fairness', 'triage', label='group approval rates', color=PURPLE, fontcolor=PURPLE)
g.edge('applicants', 'triage', label='alt-data signals')
g.edge('triage', 'explain', label='merit score +\nfairness flag')
g.edge('kb', 'explain', label='similarity search')
g.edge('explain', 'compliance', label='draft explanation')
g.edge('compliance', 'escalation', label='blocked? y/n')
g.edge('escalation', 'auto', label='not blocked')
g.edge('escalation', 'human', label='blocked \u2192\npending review', color=RED, fontcolor=RED)
g.edge('human', 'audit', style='dashed')
g.edge('auto', 'audit', style='dashed')
g.edge('triage', 'audit', style='dotted', color='#aab2c5')
g.edge('explain', 'audit', style='dotted', color='#aab2c5')
g.edge('compliance', 'audit', style='dotted', color='#aab2c5')
g.edge('audit', 'dash', label='decision trace')
g.edge('dash', 'human', label='review queue UI', dir='both')

g.render('/home/claude/creditclarity/docs/architecture', cleanup=True)
print("done")
