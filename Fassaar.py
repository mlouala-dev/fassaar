from core import advanced_translate

def output(translation:str):
    # save('french', translation)
    print(translation)


advanced_translate(
    "المقدمة",
    process_flow=True,
    output_cb=output,
    lang='french',
    verbose=True
)